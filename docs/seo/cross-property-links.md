# Cross-property links to the research tracker's offerings (for the owner to apply)

Spec: `CODING_AGENT_SEO_EXISTING_OFFERINGS` sections P0-6 and 7.2. These links go on **other sites**
(opensourcemed.info and vaccinedatanavigator.org), so they are proposals, not changes made here.
PeptideOS links are left out until the owner decides P0-5.

Why: Google can currently reach `/maps/` and `/pais-cohorts.html` only through the tracker itself.
The hub (30 referring domains) and VDN (1,390 ranked keywords) are the strongest sites that could link to them.

## 1. opensourcemed.info (hub)

The hub's header menu and footer network list are generated, so edit the source rather than the pages.
Per the hub's deploy notes, don't full-run `tools/apply_chrome.py`; apply it the way the last hub nav change was applied.

### Header > Tools panel: `tools/apply_chrome.py`, `NAV_GROUPS`, after the "Recruiting trials" entry

```python
        (TRACKER + "maps/", None, "Medical Freedom Maps", "US state health laws: vaccine exemptions, licensure compacts, certificate of need, scope of practice and more, with sources", "globe", ""),
        (TRACKER + "pais-cohorts.html", None, "PAIS cohort database", "32 research cohorts studying illness after infection, with design, size, follow-up and publications", "users", ""),
```

### Footer "Tracker tools" line: `partials/network-list.html`

Append after the "Embed widget" link:

```html
 · <a href="https://research.opensourcemed.info/maps/">US state health law maps</a> · <a href="https://research.opensourcemed.info/pais-cohorts.html">Post-acute infection syndrome cohort database</a>
```

### Research library: `research-library.html`

Add one contextual line wherever the library introduces the tracker's resources:

```html
<p>Also from the Research Tracker: <a href="https://research.opensourcemed.info/maps/">US state health law maps</a> (12 layers; each value is cited to its source or marked "Not verified") and the <a href="https://research.opensourcemed.info/pais-cohorts.html">post-acute infection syndrome cohort database</a>.</p>
```

## 2. vaccinedatanavigator.org (VDN)

Per spec 7.2. VDN was on hold on 2026-12-10, so check its current state before editing.

```html
<p>Related research from OSMF: <a href="https://research.opensourcemed.info/pais-cohorts/disease/covid-19-vaccine.html">Post-vaccination syndrome cohorts</a> · <a href="https://research.opensourcemed.info/trials/index.html">Post-viral clinical trials</a></p>
```

## 3. Still the owner's decision

- **P0-5 PeptideOS:** may contextual links be added from related pages (for example
  `access/bpc-157-pentadecapeptide-therapy.html` → `/peptideos/compounds/bpc-157.html`), and may PeptideOS return to the menu?
- **4.6 Peptide calculator:** PeptideOS policy excludes reconstitution and dose amounts. Not built.
- **P0-1 Search Console:** `research.opensourcemed.info` needs its own property (the existing property covers the apex domain only).
  - Verify it with a DNS TXT record.
  - Submit `https://research.opensourcemed.info/sitemap.xml`.
  - Use URL Inspection on `/`, `/peptideos/compounds/ghk-cu.html`, `/maps/vaccine-exemption/texas/`,
    `/trials/long-covid-recruiting.html` and `/pais-cohorts.html`.
  - Submit the same sitemap in Bing Webmaster Tools.
