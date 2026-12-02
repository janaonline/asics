"""The site crawl: a priority pass and a breadth-first crawl of an agency's own website, the crawl state,
the completeness flag, the Site Pages inventory and the local search index.

The crawl fetches only through the fetch chain (links/fetch_chain.py), so robots.txt, the per-host limit,
the copy marks, the shared cache, the failure cache and the scan queue apply unchanged. Nothing here is
tied to a city, a State, an agency or a domain: what a page type is comes from data/priority_pages.yaml.
No model call is made.
"""
