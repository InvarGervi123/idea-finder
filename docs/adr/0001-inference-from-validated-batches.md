# ADR 0001: Connect validated batches to managed Ollama

**Status** Accepted

The validator stored redacted rows and omitted source URLs. The previous
inference CLI accepted Posts with public URLs. Passing original input back to
inference would discard the validation and privacy boundary.

Read from SQLite by batch ID after applying the existing batch gate. Resolve a
promoted general-profile Ollama model from the existing registry. Use an
internal URN for result identity and rely on the dashboard URL filter to avoid
publishing it as a hyperlink. Preserve direct source and aggregate workflows.

This keeps ingestion deduplication and lets rejected batches be corrected and
reimported. A synthetic test verifies privacy, failure and replay. Reusing raw
Posts would reopen the data path. Invented public URLs would misrepresent
provenance. A dispatcher or queue adds infrastructure to a bounded local job.
