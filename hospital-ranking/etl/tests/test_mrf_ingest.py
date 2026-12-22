"""Offline unit tests: cms-hpt.txt parser, streaming CSV/JSON MRF parsers, extract
assembly and the offline-rebuild determinism of etl/ingest_mrf_prices.py.

Run: npm run test:etl   (python -m unittest discover -s etl/tests -v)
"""

from __future__ import annotations

import gzip
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ETL = Path(__file__).resolve().parents[1]
ROOT = ETL.parent
FIX = ROOT / "tests" / "fixtures" / "mrf"
sys.path.insert(0, str(ETL))

import ingest_mrf_prices as ing  # noqa: E402
from mrf_parsers import UnsupportedFormat, iter_mrf, looks_like_cms_hpt, parse_cms_hpt  # noqa: E402
from price_contract import CodeIndex, contract_problems, dump_json  # noqa: E402

CODES = CodeIndex()
KEEP = ing.make_keep(CODES)
HOSPITAL = {
    "id": "hosp-cms-990001", "cmsProviderId": "990001", "name": "West Mercy Hospital",
    "city": "Fullerton", "state": "CA", "zip": "92832", "hospitalType": "Acute Care Hospitals",
    "latitude": 33.87, "longitude": -117.92,
}
OTHER = {**HOSPITAL, "id": "hosp-cms-990002", "cmsProviderId": "990002", "name": "West Mercy Surgical Center"}


def by_desc(lines):
    return {ln["description"]: ln for ln in lines}


class CmsHptTests(unittest.TestCase):
    def test_parse_entries(self):
        text = (FIX / "cms-hpt.txt").read_text(encoding="utf-8")
        self.assertTrue(looks_like_cms_hpt(text))
        entries = parse_cms_hpt(text)
        self.assertEqual([e["location_name"] for e in entries], [
            "West Mercy Hospital", "West Mercy Surgical Center",
            "West Mercy Imaging (no blank line before this entry)"])
        self.assertEqual(entries[0]["mrf_url"], "https://www.westmercy.example/mrf/west-mercy_standardcharges.csv")
        self.assertEqual(entries[0]["source_page_url"], "https://www.westmercy.example/price-transparency")
        self.assertEqual(entries[0]["contact_email"], "pricing@westmercy.example")
        self.assertEqual(entries[2]["mrf_url"], "http://www.westmercy.example/mrf/imaging.csv")

    def test_html_is_not_cms_hpt(self):
        self.assertFalse(looks_like_cms_hpt("<html><body>mrf-url: x</body></html>"))
        self.assertFalse(looks_like_cms_hpt("User-agent: *\nDisallow: /"))

    def test_origins(self):
        self.assertEqual(ing.origins_for("http://www.example.org/locations/x"),
                         ["https://www.example.org", "https://example.org"])
        self.assertEqual(ing.origins_for("https://health.example.org/"),
                         ["https://health.example.org", "https://www.health.example.org",
                          "https://www.example.org", "https://example.org"])

    def test_strict_location_match(self):
        from price_contract import StrictHospitalMatcher

        m = StrictHospitalMatcher([HOSPITAL, OTHER])
        self.assertTrue(ing.strict_match(m, HOSPITAL, "West Mercy Hospital")[0])
        self.assertFalse(ing.strict_match(m, HOSPITAL, "West Mercy Surgical Center")[0])
        self.assertFalse(ing.strict_match(m, HOSPITAL, "East Mercy Hospital")[0])

    def test_location_name_is_resolved_state_wide_not_with_the_targets_city(self):
        # Regression (audit 2026-12-21): cms-hpt.txt states no city, and the target's own city
        # used to be passed as the source's, so Eureka's file attached to Orange and Burbank.
        from price_contract import StrictHospitalMatcher

        def hosp(ccn, name, city):
            return {**HOSPITAL, "id": f"hosp-cms-{ccn}", "cmsProviderId": ccn, "name": name, "city": city, "zip": ""}

        eureka = hosp("050006", "PROVIDENCE ST JOSEPH HOSPITAL", "EUREKA")
        orange = hosp("050069", "PROVIDENCE ST. JOSEPH HOSPITAL", "ORANGE")
        burbank = hosp("050235", "PROVIDENCE SAINT JOSEPH MEDICAL CTR", "BURBANK")
        m = StrictHospitalMatcher([eureka, orange, burbank])
        name = "Providence St Joseph Hospital Eureka"
        self.assertTrue(ing.strict_match(m, eureka, name)[0])
        self.assertFalse(ing.strict_match(m, orange, name)[0])
        self.assertFalse(ing.strict_match(m, burbank, name)[0])
        # a city named only in the MRF's own header or file name also singles one out
        ok, how, _ = ing.strict_match(m, orange, "Providence St Joseph Hospital",
                                      ("St  Joseph Hospital of Orange",))
        self.assertTrue(ok)
        self.assertTrue(how.endswith("+named-city"), how)
        # an exact full name ("Medical Center" vs "Hospital") singles out Burbank
        ok, how, _ = ing.strict_match(m, burbank, "Providence Saint Joseph Medical Center")
        self.assertTrue(ok)
        self.assertTrue(how.endswith("+exact-name"), how)
        # nothing singles one out -> attached to none
        for h in (eureka, orange, burbank):
            self.assertFalse(ing.strict_match(m, h, "Providence St Joseph Hospital")[0])
        # a cms-hpt.txt served from exactly one candidate's own website singles it out
        ok, how, _ = ing.strict_match(m, orange, "Providence St Joseph Hospital", (), None, frozenset({"050069"}))
        self.assertTrue(ok)
        self.assertTrue(how.endswith("+own-website"), how)

    def test_own_website_never_overrides_a_name_token_the_hospital_lacks(self):
        # Regression (extracts-415 rebuild): Baldwin's file is listed on the Macon hospital's site;
        # both names are subsets of "Atrium Health Navicent Baldwin", and the website must not
        # hand Milledgeville's prices to Macon.
        from price_contract import StrictHospitalMatcher

        macon = {**HOSPITAL, "id": "hosp-cms-110107", "cmsProviderId": "110107", "state": "GA",
                 "name": "ATRIUM HEALTH NAVICENT THE MEDICAL CENTER", "city": "MACON", "zip": ""}
        baldwin = {**macon, "id": "hosp-cms-110150", "cmsProviderId": "110150",
                   "name": "NAVICENT HEALTH BALDWIN", "city": "MILLEDGEVILLE"}
        m = StrictHospitalMatcher([macon, baldwin])
        name = "Atrium Health Navicent Baldwin"
        for h in (macon, baldwin):
            ok, how, _ = ing.strict_match(m, h, name, (), None, frozenset({"110107"}))
            self.assertFalse(ok, (h["cmsProviderId"], how))

    def test_license_state_rejects_only_when_it_names_another_hospital(self):
        from price_contract import StrictHospitalMatcher

        de = {**HOSPITAL, "id": "hosp-cms-083300", "cmsProviderId": "083300",
              "name": "NEMOURS CHILDREN'S HOSPITAL, DELAWARE", "city": "WILMINGTON", "state": "DE", "zip": ""}
        fl = {**de, "id": "hosp-cms-103304", "cmsProviderId": "103304",
              "name": "NEMOURS CHILDRENS HOSPITAL, FLORIDA", "city": "ORLANDO", "state": "FL"}  # CMS spelling
        m = StrictHospitalMatcher([de, fl])
        # Orlando's file (licensed in FL, where the name is a real hospital) never prices Delaware
        ok, how, _ = ing.strict_match(m, de, "NEMOURS CHILDREN'S HOSPITAL", (), "FL")
        self.assertFalse(ok)
        self.assertEqual(how, "license_state_points_to_another_hospital")
        # a license_state slip naming a state with no such hospital is not held against the file
        self.assertTrue(ing.strict_match(m, de, "NEMOURS CHILDREN'S HOSPITAL", (), "CA")[0])

    def test_campus_names_go_to_their_own_campus(self):
        from price_contract import StrictHospitalMatcher

        main = {**HOSPITAL, "id": "hosp-cms-043300", "cmsProviderId": "043300",
                "name": "ARKANSAS CHILDREN'S HOSPITAL", "city": "LITTLE ROCK", "state": "AR", "zip": ""}
        nw = {**main, "id": "hosp-cms-043301", "cmsProviderId": "043301",
              "name": "ARKANSAS CHILDREN'S NORTHWEST, INC", "city": "SPRINGDALE"}
        m = StrictHospitalMatcher([main, nw])
        self.assertTrue(ing.strict_match(m, main, "Arkansas Children's Hospital")[0])
        self.assertFalse(ing.strict_match(m, nw, "Arkansas Children's Hospital")[0])
        self.assertTrue(ing.strict_match(m, nw, "Arkansas Children's Northwest")[0])
        self.assertFalse(ing.strict_match(m, main, "Arkansas Children's Northwest")[0])

    def test_system_level_name_never_matches_by_name(self):
        # "X Health System" may be a system-wide file covering several hospitals.
        from price_contract import StrictHospitalMatcher

        m = StrictHospitalMatcher([HOSPITAL, OTHER])
        for name in ("West Mercy Health System", "West Mercy Network", "West Mercy Health Partners"):
            self.assertFalse(ing.strict_match(m, HOSPITAL, name)[0], name)
        # an explicit CCN still attaches it
        self.assertEqual(m.match(["West Mercy Health System"], "CA", {"Fullerton"}, set(), ccn="990001")[1], "ccn")


class CsvParserTests(unittest.TestCase):
    def test_tall_groups_payers_and_filters_codes(self):
        meta, lines, layout = iter_mrf(FIX / "v2_tall.csv", KEEP)
        self.assertEqual(layout, "csv-tall")
        self.assertEqual(meta["last_updated_on"], "2026-03-01")
        self.assertEqual(meta["location_name"], "West Mercy Hospital")
        self.assertEqual(meta["license_state"], "CA")
        d = by_desc(lines)
        # 99213 and MS-DRG 470 are not in procedures.json: not kept.
        self.assertNotIn("Office visit", d)
        self.assertNotIn("Major joint replacement", d)
        colo = d["Colonoscopy diagnostic"]
        self.assertEqual(colo["all_codes"], "CPT:45378 | RC:750")
        self.assertEqual((colo["cash"], colo["gross"]), (1200.0, 2400.0))
        self.assertEqual(sorted(r["dollar"] for r in colo["rates"]), [900.0, 1100.0])  # percent-only row has no dollar
        self.assertEqual(len(d["Cesarean section w/o sterilization w/o CC/MCC"]["rates"]), 2)
        self.assertEqual(d["Colonoscopy with modifier"]["modifiers"], "PT")
        self.assertIn("Colonoscopy suffix code", d)  # kept so the contract can quarantine it

    def test_wide_v3_spaced_pipes(self):
        meta, lines, layout = iter_mrf(FIX / "v3_wide.csv", KEEP)
        self.assertEqual(layout, "csv-wide")
        self.assertEqual(meta["last_updated_on"], "4/1/2026")
        self.assertEqual(meta["version"], "3.0.0")
        d = by_desc(lines)
        self.assertNotIn("Unrelated item", d)
        mri = d["MRI brain without contrast"]
        self.assertEqual(mri["all_codes"], "RC:611 | CPT:70551")
        self.assertEqual(mri["billing_class"], "facility")
        self.assertEqual({(r["payer"], r["plan"], r["dollar"]) for r in mri["rates"]},
                         {("Platform Health", "PPO", 400.0), ("Region Health", "HMO", 250.0)})
        self.assertIsNone(d["MRI brain no billing class"]["billing_class"])
        self.assertEqual([r["payer"] for r in d["Colonoscopy"]["rates"]], ["Platform Health"])

    def test_gzip_and_zip_match_plain(self):
        plain = iter_mrf(FIX / "v2_tall.csv", KEEP)
        with tempfile.TemporaryDirectory() as tmp:
            gz = Path(tmp) / "mrf.csv.gz"
            gz.write_bytes(gzip.compress((FIX / "v2_tall.csv").read_bytes()))
            zp = Path(tmp) / "mrf.zip"
            with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("README.txt", "notes")
                z.write(FIX / "v2_tall.csv", "standardcharges.csv")
            self.assertEqual(iter_mrf(gz, KEEP), plain)
            self.assertEqual(iter_mrf(zp, KEEP), plain)

    def test_html_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.csv"
            p.write_text("<!DOCTYPE html><html>Access denied</html>", encoding="utf-8")
            with self.assertRaises(UnsupportedFormat):
                iter_mrf(p, KEEP)


class JsonParserTests(unittest.TestCase):
    def test_v2_json(self):
        meta, lines, layout = iter_mrf(FIX / "v2.json", KEEP)
        self.assertEqual(layout, "json")
        self.assertEqual(meta["last_updated_on"], "2026-02-15")
        self.assertEqual(meta["location_name"], "West Mercy Hospital")
        self.assertEqual(meta["license_number"], "50056")
        self.assertEqual(len(lines), 3)  # 2 colonoscopy charge rows + cesarean; LOCAL item dropped
        colo = [ln for ln in lines if ln["description"] == "Colonoscopy"]
        self.assertEqual([ln["modifiers"] for ln in colo], [None, "PT"])
        self.assertEqual([r["dollar"] for r in colo[0]["rates"]], [900.0])

    def test_metadata_after_items_and_gzip(self):
        with tempfile.TemporaryDirectory() as tmp:
            gz = Path(tmp) / "mrf.json.gz"
            gz.write_bytes(gzip.compress((FIX / "v3_meta_last.json").read_bytes()))
            meta, lines, layout = iter_mrf(gz, KEEP)
        self.assertEqual(meta["last_updated_on"], "2026-04-01")
        self.assertEqual(meta["location_name"], "West Mercy Hospital|West Mercy Surgical Center")
        self.assertEqual(lines[0]["all_codes"], "CPT:70551")


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _extract(self, fixture: str, url: str, location: str = "West Mercy Hospital",
                 retrieved: str = "2026-05-01T12:00:00Z") -> Path:
        src = {"ccn": HOSPITAL["cmsProviderId"], "mrfUrl": url,
               "cmsHptUrl": "https://www.westmercy.example/cms-hpt.txt", "sourcePageUrl": None,
               "locationName": location, "hospitalMatch": "name+city", "retrievedAt": retrieved}
        raw = ing.build_extract(FIX / fixture, CODES, src, {"sha256": "ab" * 32, "bytes": 1})
        path = self.tmp / f"{HOSPITAL['cmsProviderId']}-{ing.url_hash(url)}.json.gz"
        ing.save_extract(path, raw)
        return path

    def test_rows_follow_contract_and_rebuild_is_identical(self):
        self._extract("v2_tall.csv", "https://www.westmercy.example/mrf/a.csv")
        self._extract("v2.json", "https://www.westmercy.example/mrf/b.json")
        self._extract("v3_wide.csv", "https://www.westmercy.example/mrf/c.csv")
        hospitals = [HOSPITAL, OTHER]
        rows, meta, q = ing.assemble(self.tmp, CODES, hospitals)
        rows2, meta2, q2 = ing.assemble(self.tmp, CODES, hospitals)
        self.assertEqual(dump_json(rows), dump_json(rows2))
        self.assertEqual(dump_json(meta), dump_json(meta2))
        self.assertEqual(dump_json(q.to_dict()), dump_json(q2.to_dict()))
        by_id = {h["id"]: h for h in hospitals}
        keys = [(r["hospitalId"], r["procedureId"]) for r in rows]
        self.assertEqual(keys, sorted(set(keys)))
        for r in rows:
            self.assertEqual(contract_problems(r, CODES, by_id), [], r)
            self.assertEqual(r["priceSource"], "hospital_mrf")
            self.assertTrue(r["mrfUrl"].startswith("https://"))
        got = {r["procedureId"]: r for r in rows}
        # Colonoscopy: v2 tall (2026-03-01) and v3 wide (2026-04-01) -> newest vintage wins.
        colo = got["proc-colonoscopy"]
        self.assertEqual(colo["priceVintage"], "2026-04-01")
        self.assertEqual(colo["mrfUrl"], "https://www.westmercy.example/mrf/c.csv")
        self.assertEqual((colo["cashMedian"], colo["grossCharge"], colo["negotiatedMedian"]), (1200, 2400, 900))
        # Cesarean: tall (2026-03-01, 2 plans) beats JSON (2026-02-15).
        ces = got["proc-cesarean"]
        self.assertEqual((ces["negotiatedLow"], ces["negotiatedHigh"], ces["payerCount"]), (12000, 14000, 2))
        self.assertIsNone(ces["cashMedian"])  # gross is never copied into cash
        self.assertEqual(ces["matchedCodes"], ["MS-DRG:788"])
        mri = got["proc-mri-brain"]
        self.assertEqual((mri["cashMedian"], mri["negotiatedLow"], mri["negotiatedHigh"]), (1080, 250, 400))
        self.assertEqual(mri["priceVintage"], "2026-04-01")
        self.assertEqual(meta["referenceDate"], "2026-05-01")
        for reason in ("line:has_modifier", "line:code_with_modifier_or_suffix", "line:billing_class_missing",
                       "row:duplicate_superseded"):
            self.assertIn(reason, q.counts, reason)

    def test_zero_placeholder_is_not_a_modifier(self):
        # Baptist Health Arkansas writes "0" in the modifiers column of every line to mean none;
        # "00" is the Aetna global component (beside 26/TC) and stays a modifier.
        from price_contract import line_scope_problem

        for none in (None, "", "0", " 0 "):
            self.assertIsNone(line_scope_problem("outpatient_procedure", "outpatient", "facility", none), none)
        for real in ("26", "TC", "LT", "59", "00", "0|0", "000", "AS|51"):
            self.assertEqual(line_scope_problem("outpatient_procedure", "outpatient", "facility", real),
                             "line:has_modifier", real)
        # the placeholder fixes the modifier reading only; a blank billing class is still rejected
        self.assertEqual(line_scope_problem("outpatient_procedure", "outpatient", None, "0"),
                         "line:billing_class_missing")

    def test_other_campus_and_future_vintage_are_quarantined(self):
        self._extract("v2_tall.csv", "https://www.westmercy.example/mrf/a.csv", location="West Mercy Surgical Center")
        self._extract("v3_wide.csv", "https://www.westmercy.example/mrf/c.csv", retrieved="2026-03-15T00:00:00Z")
        rows, _meta, q = ing.assemble(self.tmp, CODES, [HOSPITAL, OTHER])
        self.assertEqual(rows, [])
        self.assertIn("file:cms_hpt_location_no_longer_matches", q.counts)
        self.assertIn("row:vintage_after_retrieval", q.counts)

    def test_one_file_never_prices_two_hospitals(self):
        # The same mrf-url under two location names, each resolving to a different CCN.
        twin = {**HOSPITAL, "id": "hosp-cms-990003", "cmsProviderId": "990003", "name": "North Mercy Hospital"}
        url = "https://www.westmercy.example/mrf/a.csv"
        self._extract("v2_tall.csv", url)
        src = {"ccn": twin["cmsProviderId"], "mrfUrl": url, "cmsHptUrl": "https://www.westmercy.example/cms-hpt.txt",
               "sourcePageUrl": None, "locationName": "North Mercy Hospital", "hospitalMatch": "name+city",
               "retrievedAt": "2026-05-01T12:00:00Z"}
        raw = ing.build_extract(FIX / "v2_tall.csv", CODES, src, {"sha256": "ab" * 32, "bytes": 1})
        ing.save_extract(self.tmp / f"{twin['cmsProviderId']}-{ing.url_hash(url)}.json.gz", raw)
        rows, _meta, q = ing.assemble(self.tmp, CODES, [HOSPITAL, OTHER, twin])
        self.assertEqual(rows, [])
        self.assertEqual(q.counts["file:mrf_url_claimed_by_several_hospitals"], 2)

    def test_rows_carry_this_rebuilds_match_label(self):
        self._extract("v2_tall.csv", "https://www.westmercy.example/mrf/a.csv")
        rows, _meta, _q = ing.assemble(self.tmp, CODES, [HOSPITAL, OTHER])
        self.assertTrue(rows)
        self.assertEqual({r["hospitalMatch"] for r in rows}, {"name-unique-in-state"})

    def test_stale_codes_key_is_refused(self):
        p = self._extract("v2.json", "https://www.westmercy.example/mrf/b.json")
        raw = json.loads(gzip.decompress(p.read_bytes()))
        raw["codesKey"] = "something-else"
        p.write_bytes(gzip.compress(json.dumps(raw).encode()))
        rows, _meta, q = ing.assemble(self.tmp, CODES, [HOSPITAL])
        self.assertEqual(rows, [])
        self.assertIn("file:extract_unusable_needs_redownload", q.counts)


class ProgressTests(unittest.TestCase):
    def test_advance_never_skips_pending(self):
        order = ["A", "B", "C", "D"]
        prog = {"nextIndex": 0, "done": {"A": {}, "C": {}}, "failed": {}}
        ing.advance(prog, order)
        self.assertEqual(prog["nextIndex"], 1)  # B pending: stop there even though C is done
        prog["failed"]["B"] = "no_cms_hpt_txt"
        ing.advance(prog, order)
        self.assertEqual(prog["nextIndex"], 3)


if __name__ == "__main__":
    unittest.main()
