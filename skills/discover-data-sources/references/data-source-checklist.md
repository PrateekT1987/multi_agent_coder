# Data source evaluation checklist

Score/verify each candidate on:

- **Relevance:** covers the entities and fields the spec needs.
- **Authority & stability:** official documentation/source; stable URL and
  versioning; not a random scraping endpoint.
- **Access:** reachable without undocumented credentials; API key/rate limits
  documented; reasonable response size.
- **License / terms:** explicit license or terms allow the intended use and
  redistribution; note attribution requirements.
- **Freshness:** update cadence is known and acceptable; retrieve date recorded.
- **Schema & quality:** fields, types, nulls, duplicates, units, timezone,
  encoding, and sample rows are inspected with `profile_data.py`.
- **Privacy & security:** no unnecessary PII/secrets; credentials come from
  environment variables; untrusted data is never executed or deserialized
  unsafely.
- **Fallback:** offline fixture, cached sample, or explicit degradation path.

Red flags:

- No license or terms found for a large external dataset.
- A URL/API that has not been fetched successfully.
- A sample invented from memory instead of observed output.
- Credentials or tokens placed in docs/code.
- Massive dataset with no plan for sampling, pagination, or storage.
- Personal data collected without a minimization/redaction plan.
