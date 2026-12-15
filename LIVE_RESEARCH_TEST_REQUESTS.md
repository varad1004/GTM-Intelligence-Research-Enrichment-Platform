# Outmate Live Research Test Requests

Use these prompts in the Outmate frontend after selecting **Live Data (Tavily)**.

## Recommended First Test

```text
Find B2B SaaS companies in India with 100–1000 employees and identify their CEOs or founders.
```

Use a limit of 5 companies for the first test. Live evidence is retrieved from search snippets and is labeled as observed, not independently verified.

## Optional Short Prompt

```text
Find B2B SaaS companies in India with 100-1000 employees.
```

## Other Test Requests

### Fintech

```text
Find fintech startups in Bengaluru, India, and identify their founders or CEOs. Include employee range and supporting source URLs.
```

### Cybersecurity

```text
Find cybersecurity companies in the United States with 50–500 employees and identify their founders or CEOs. Include source URLs and evidence.
```

### Recent Funding

```text
Find Indian technology companies that recently raised funding and identify their founders or CEOs. Include funding evidence and supporting source URLs.
```

### Healthcare Technology

```text
Find healthcare technology companies in India with 100–1000 employees and identify their CEOs or founders. Include source URLs and evidence.
```

## Before Testing

1. Set `DATA_PROVIDER=live` in `d:\projects\outmate\.env`.
2. Ensure `TAVILY_API_KEY` is configured in `.env`.
3. Restart the FastAPI backend.
4. Start the frontend.
5. Select **Live Data (Tavily)** in the frontend.

## What to Verify

- The result is labeled **LIVE · TAVILY**.
- Company names come from live search results.
- Source URLs are genuine and open successfully.
- Employee ranges are supported by evidence.
- CEO or founder names are supported by evidence.
- Missing information is shown as **Not available**.
- Demo company names do not appear in Live Mode.
- Evidence can be opened in the company detail panel.

Do not invent or assume missing employee counts, leadership names, funding details, or company websites.
