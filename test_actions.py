import base64
import csv
import io
import tempfile
import unittest
import urllib.request
import zipfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import actions


class FakeResponse:
    def __init__(self, data):
        self.data = data
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self.data if size < 0 else self.data[:size]


class ActionTests(unittest.TestCase):
    def test_fetch_domains_dry_run_uses_cached_file_without_network(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(actions, "INPUT_DIR", Path(temp)), patch.object(
            actions.urllib.request, "urlopen"
        ) as urlopen:
            cached = Path(temp) / "whoisds-2026-12-15.zip"
            cached.write_bytes(b"cached")
            result, message = actions.fetch_domains({}, dry_run=True)
            self.assertEqual(result["source_date"], "2026-12-15")
            self.assertIn("Would use cached", message)
            self.assertEqual(result["source_file"], str(cached))
            urlopen.assert_not_called()

    def test_fetch_domains_downloads_and_validates_public_zip(self):
        encoded = base64.b64encode(b"2026-12-15.zip").decode()
        html = f'<a href="//www.whoisds.com//whois-database/newly-registered-domains/{encoded}/nrd">Download</a>'
        zip_data = io.BytesIO()
        with zipfile.ZipFile(zip_data, "w") as archive:
            archive.writestr("domains.txt", "texas-roofing-group.com\n")
        with tempfile.TemporaryDirectory() as temp, patch.object(actions, "INPUT_DIR", Path(temp)), patch.object(
            actions.urllib.request, "urlopen", side_effect=[FakeResponse(html.encode()), FakeResponse(zip_data.getvalue())]
        ):
            result, _ = actions.fetch_domains({})
            self.assertEqual(Path(result["source_file"]).name, "whoisds-2026-12-15.zip")
            self.assertGreater(result["download_bytes"], 0)
            self.assertTrue(zipfile.is_zipfile(result["source_file"]))

    def test_ingest_filters_trade_and_rollup_domains(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "domains.txt"
            source.write_text("texas-roofing-group.com\nsmalltownplumber.com\nvet-partners.com\nbrightviewlandscapingholdings.com\nunspoold.com\nteamoverse.com\nveteranpartners.com\n", encoding="utf-8")
            result, _ = actions.ingest_domains({"source_file": str(source), "source_date": "2026-12-16"})
        self.assertIn("brightviewlandscapingholdings.com", [x["domain"] for x in result["candidates"]])
        texas = next(x for x in result["candidates"] if x["domain"] == "texas-roofing-group.com")
        self.assertEqual(texas["search_name"], "texas roofing group")
        self.assertFalse({"unspoold.com", "teamoverse.com", "veteranpartners.com"} & {x["domain"] for x in result["candidates"]})

    def test_rdap_uses_authoritative_verisign_com_service(self):
        data = {"entities": [{"roles": ["registrar"], "vcardArray": ["vcard", [["fn", {}, "text", "Test Registrar"]]]}], "events": [{"eventAction": "registration", "eventDate": "2026-12-14T00:00:00Z"}]}
        with patch.object(actions, "_get_json", return_value=(200, data)) as get_json:
            result = actions._rdap("example.com")
        self.assertEqual(get_json.call_args.args[0], "https://rdap.verisign.com/com/v1/domain/example.com")
        self.assertEqual(result["registrar"], "Test Registrar")
        self.assertEqual(result["registered_date"], "2026-12-14T00:00:00Z")

    def test_json_get_retries_rate_limit_then_succeeds(self):
        responses = [HTTPError("https://rdap.verisign.com", 429, "rate limit", Message(), None), FakeResponse(b"{\"ok\":true}")]
        with patch.object(actions.urllib.request, "urlopen", side_effect=responses) as urlopen, patch.object(actions.time, "sleep") as sleep:
            status, data = actions._get_json("https://rdap.verisign.com/com/v1/domain/example.com")
        self.assertEqual((status, data), (200, {"ok": True}))
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once()

    def test_candidate_prioritization_diversifies_sectors_and_keeps_explicit_rollups_first(self):
        candidates = [
            {"domain": "averylawyer.com", "trade": "law firms", "trade_matches": ["law firms"], "trade_website_coverage_pct": 95.6, "rollup_terms": []},
            {"domain": "bettylawyer.com", "trade": "law firms", "trade_matches": ["law firms"], "trade_website_coverage_pct": 95.6, "rollup_terms": []},
            {"domain": "vetgroup.com", "trade": "veterinary", "trade_matches": ["veterinary"], "trade_website_coverage_pct": 94.7, "rollup_terms": ["group"]},
            {"domain": "bobvet.com", "trade": "veterinary", "trade_matches": ["veterinary"], "trade_website_coverage_pct": 94.7, "rollup_terms": []},
        ]
        ranked = actions._prioritize_candidates(candidates)
        self.assertEqual(ranked[0]["domain"], "vetgroup.com")
        self.assertEqual({ranked[1]["trade"], ranked[2]["trade"]}, {"law firms", "veterinary"})

    def test_public_news_query_parses_hits_and_matches_candidate(self):
        candidate = {"domain": "guildgaragedoorgroup.com", "trade": "garage doors", "search_name": "guild garage door group"}
        payload = {"outputs": {"ingest_domains": {"candidates": [candidate]}}}
        xml = b'<rss><channel><item><title>Guild Garage Door Group Acquires Local Door Co</title><link>https://news.google.com/rss/articles/sample</link><pubDate>Tue, 15 Dec 2026 12:00:00 GMT</pubDate><source url="example.com">Example News</source></item></channel></rss>'
        with patch.object(actions.urllib.request, "urlopen", return_value=FakeResponse(xml)) as urlopen:
            result, message = actions.search_public_news(payload)
        self.assertEqual(result["news_by_domain"][candidate["domain"]]["matched_news_count"], 1)
        self.assertTrue(result["news_by_domain"][candidate["domain"]]["news_hits"][0]["candidate_name_match"])
        self.assertIn("discovery only", message)
        self.assertIn("guild garage door group", actions.urllib.parse.parse_qs(actions.urllib.parse.urlparse(urlopen.call_args.args[0].full_url).query)["q"][0])

    def test_news_rss_retries_rate_limit_then_succeeds(self):
        xml = b"<rss><channel /></rss>"
        responses = [HTTPError("https://news.google.com", 429, "rate limit", Message(), None), FakeResponse(xml)]
        with patch.object(actions.urllib.request, "urlopen", side_effect=responses) as urlopen, patch.object(actions.time, "sleep") as sleep:
            _, status = actions._fetch_news_rss(urllib.request.Request("https://news.google.com/rss/search"))
        self.assertEqual(status, "ok")
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once()

    def test_news_rss_returns_retryable_failure_status_after_exhaustion(self):
        error = HTTPError("https://news.google.com", 429, "rate limit", Message(), None)
        with patch.object(actions.urllib.request, "urlopen", side_effect=error) as urlopen, patch.object(actions.time, "sleep"):
            root, status = actions._fetch_news_rss(urllib.request.Request("https://news.google.com/rss/search"))
        self.assertIsNone(root)
        self.assertEqual(status, "http_429")
        self.assertEqual(urlopen.call_count, 2)

    def test_public_news_dry_run_does_not_request_network(self):
        payload = {"outputs": {"ingest_domains": {"candidates": [{"domain": "guildgaragedoorgroup.com"}]}}}
        with patch.object(actions.urllib.request, "urlopen") as urlopen:
            result, _ = actions.search_public_news(payload, dry_run=True)
        urlopen.assert_not_called()
        self.assertEqual(result["news_by_domain"]["guildgaragedoorgroup.com"]["news_status"], "dry_run")

    def test_ingest_uses_download_stage_file_and_date(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "domains.txt"
            source.write_text("hvac-partners.com\n", encoding="utf-8")
            result, _ = actions.ingest_domains({"outputs": {"fetch_domains": {"source_file": str(source), "source_date": "2026-12-15"}}})
        self.assertEqual(result["source_date"], "2026-12-15")
        self.assertEqual(result["candidates"][0]["domain"], "hvac-partners.com")

    def test_site_marks_coming_soon_response_as_placeholder(self):
        response = FakeResponse(b"<html><title>Coming Soon</title><h1>92hvac.com</h1></html>")
        with patch.object(actions.urllib.request, "urlopen", return_value=response) as urlopen:
            status = actions._site("92hvac.com")
        self.assertEqual(status, "placeholder:200")
        self.assertEqual(urlopen.call_args.args[0].get_method(), "GET")

    def test_site_http_error_is_not_live(self):
        error = HTTPError("https://example.com", 403, "forbidden", Message(), None)
        with patch.object(actions.urllib.request, "urlopen", side_effect=error):
            status = actions._site("example.com")
        self.assertEqual(status, "http_error:403")

    def test_score_is_sorted_and_explainable(self):
        payload = {"outputs": {"ingest_domains": {"source_date": "2026-01-15"}, "enrich_candidates": {"enriched": [
            {"domain": "low.com", "trade_matches": ["roofing"], "site_status": "unreachable"},
            {"domain": "high.com", "trade_matches": ["roofing", "dental"], "has_rollup_term": True, "rollup_terms": ["group", "partners"], "registered_date": "2026-01-01", "site_status": "live:200"},
        ]}, "search_public_news": {"news_by_domain": {"high.com": {"news_status": "ok", "news_hits": [
            {"candidate_name_match": True, "acquisition_language": True, "publisher_domain": "a.example"},
            {"candidate_name_match": True, "acquisition_language": True, "publisher_domain": "b.example"},
            {"candidate_name_match": True, "acquisition_language": True, "publisher_domain": "a.example"},
        ]}}}}}
        result, _ = actions.score_candidates(payload)
        self.assertEqual(result["scored"][0]["domain"], "high.com")
        self.assertEqual(result["scored"][0]["score"], 10)
        self.assertEqual(result["scored"][0]["signal_level"], "strong")
        self.assertTrue(any("verify the original source" in reason for reason in result["scored"][0]["score_reasons"]))

    @patch.object(actions, "_rdap", return_value={"rdap_status": 200, "registered_date": "2026-01-01", "registrar": "test"})
    @patch.object(actions, "_site", return_value="live:200")
    def test_enrichment_offline_mocked(self, site, rdap):
        result, _ = actions.enrich_candidates({"outputs": {"ingest_domains": {"candidates": [{"domain": "roofing-group.com", "trade": "roofing"}]}}, "max_candidates": 1})
        self.assertEqual(result["candidate_count"], 1)
        self.assertEqual(result["enriched"][0]["registered_date"], "2026-01-01")

    def test_enrichment_dry_run_does_not_request_network(self):
        payload = {"outputs": {"ingest_domains": {"candidates": [{"domain": "roofing-group.com", "trade": "roofing"}]}}}
        with patch.object(actions, "_rdap") as rdap, patch.object(actions, "_site") as site:
            result, _ = actions.enrich_candidates(payload, dry_run=True)
        rdap.assert_not_called()
        site.assert_not_called()
        self.assertEqual(result["enriched"][0]["site_status"], "dry_run")

    def test_write_report_dry_run_does_not_write(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(actions, "OUTPUT_DIR", Path(temp)):
            result, _ = actions.write_report({"outputs": {"score_candidates": {"scored": []}, "ingest_domains": {"source_date": "2026-12-16"}}}, dry_run=True)
            self.assertEqual(result["row_count"], 0)
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_history_upserts_same_day_domain_without_duplicates(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(actions, "OUTPUT_DIR", Path(temp)):
            payload = {"outputs": {"score_candidates": {"scored": [{"domain": "roofing-group.com", "trade": "roofing", "score": 3, "score_reasons": ["signal"]}]}, "ingest_domains": {"source_date": "2026-12-16"}, "review_report": {"review_note": "checked"}}}
            actions.write_report(payload)
            actions.write_report(payload)
            with (Path(temp) / "radar-history.csv").open(encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["domain"], "roofing-group.com")


if __name__ == "__main__":
    unittest.main()
