# OSMF network: shared footer, cross-site links, weekly search report

One place to describe the OSMF network, so every site shows the same footer and
related pages across sites link to each other. Standard-library Python only.

| File | What it is | Who edits it |
| --- | --- | --- |
| `network.json` | The sites, the footer columns, the small print, the Search Console settings | You, when a site joins, leaves or is renamed |
| `related-links.csv` | `from_url,to_url,to_title,topic`: one row per cross-site link | You or a script, when a new topic page appears |
| `osmf_network.py` | Renders the footer and the "Related across OSMF" boxes; `build`, `inject`, `check` | Nobody day to day |
| `cache/openpv-drug-slugs.txt` | OpenPV drug slugs from its live sitemap, refreshed weekly by the build | Automatic |
| `dist/` | Generated output for the other sites (see below) | Automatic (`build`) |

## How each site uses it

**Research Tracker (this repo).** `scripts/apply_osmf_ui.py` already gives every
page the shared chrome, including the shared OSMF footer (the package in the
open-exposures repo, `handoffs/osmf-site-shared-footer/`). It adds a "Related
across OSMF" box on every page listed in `related-links.csv`. Therapeutic-agent pages (`/agents/<slug>/`) also link to
`https://open-pv.org/drug/<slug>/` when OpenPV has a page with that slug. The daily
workflow runs `osmf_network.py build`, then `apply_osmf_ui.py`, then `check`.

**Plain-HTML sites (opensourcemed.info, PACVS Research Summit, Exposome
Navigator, Vaccine Data Navigator, OpenPV).** Two options:

1. One command in the site's build or deploy script (recommended, stays in step):

   ```bash
   # from a checkout of this repo, pointing at the site's output folder
   python network/osmf_network.py inject --site summit --base-url https://pacvsresearchsummit.com/ /path/to/summit/site
   ```

   It puts the shared footer just before `</body>` and a related box before it on
   mapped pages, between `OSMF_NETWORK_FOOTER_*` / `OSMF_RELATED_*` comments, so
   re-running replaces rather than duplicates. Add `--no-footer` if the site keeps
   its own footer and only wants the related boxes, or `--check` to preview.
   The site's old footer is left in place; delete it once the shared one looks right.

2. Copy and paste: `dist/footer-<site>.html` is a self-contained footer
   (with its own scoped CSS). `dist/related-<site>.json` lists, per page, the
   related links to show. `dist/openpv-to-tracker.csv` is the reverse drug join for
   OpenPV's drug pages.

Site ids: `osmf`, `tracker`, `vdn`, `openpv`, `exposome`, `summit`, `smashbio`.

## Adding or changing things

- **A new site:** add it to `sites` (set `in_footer`), and to a footer column if it
  should appear there. Rebuild. SMASH-BIO is listed with `in_footer: false`; flip it
  to `true` if it joins the footer.
- **A new related link:** add a row to `related-links.csv`. Each page shows at most
  four links, in file order.
- **A retired domain:** add it to `retired_domains`; `check` then flags any page
  still linking to it (spikeprotein.site is there now).

## Weekly Search Console report

`scripts/search_console_report.py`, run every Monday by
`.github/workflows/search-console-weekly.yml`, lists for each site the pages with at
least 300 impressions and under 2% click-through in the last 28 days, with their
top queries, and keeps one open GitHub issue labelled `search-console` up to date.
It only reads Search Console. Thresholds live in `network.json` → `search_console`.

What it needs (one-time, about 15 minutes, done by you):

1. In Google Cloud, create a project (or use one), enable the **Google Search
   Console API**, create a **service account** and download its JSON key.
2. In Search Console, for each property (the `gsc_property` values in
   `network.json`, e.g. `sc-domain:vaccinedatanavigator.org`), go to Settings →
   Users and permissions → Add user, paste the service account's e-mail, and give
   it **Restricted** access.
3. In this GitHub repo, Settings → Secrets and variables → Actions → New
   repository secret, name `GSC_SERVICE_ACCOUNT_JSON`, value: the whole JSON key.

Until the secret exists the workflow skips with a notice. To check which
properties the key can see: `GOOGLE_APPLICATION_CREDENTIALS=key.json python
scripts/search_console_report.py --list-properties`. If a property is a URL-prefix
property rather than a domain property, change its `gsc_property` to that URL.
`--demo` prints the report layout with made-up numbers and needs no key.
