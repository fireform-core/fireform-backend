# Template Import / Export Guide

FireForm supports exporting and importing form templates as portable **`.fireform.zip`** archives so departments can configure templates once and deploy them across multiple devices (Docker or Desktop) without manually recreating forms.

## Archive Format (v1)

Each exported archive is a self-contained ZIP file with:

```text
<name>.fireform.zip
├── manifest.json
└── pdfs/
    └── <safe-slug>_1.pdf
```

Example `manifest.json`:

```json
{
  "format": "fireform-template-bundle",
  "version": 1,
  "exported_at": "2026-12-26T15:00:00Z",
  "fireform_version": "1.1.3",
  "templates": [
    {
      "name": "ICS-209 Incident Status Summary",
      "description": "Standard incident status summary form",
      "pdf_file": "pdfs/ics_209_1.pdf",
      "pdf_sha256": "<64-char sha256 hex>",
      "fields": {
        "schema": {
          "type": "object",
          "properties": {
            "incident_name": { "type": "string" }
          }
        },
        "tables": [],
        "groups": []
      }
    }
  ]
}
```

Database `id`s and local OS `pdf_path`s are intentionally excluded from the manifest. On import, FireForm stores the PDF inside the target installation's configured template directory and assigns a new local database ID.

## API Endpoints

### Export a single template

```bash
curl -o template.fireform.zip \
  http://localhost:8000/api/v1/templates/1/export
```

### Export multiple (or all) templates

```bash
# Export specific template IDs
curl -X POST http://localhost:8000/api/v1/templates/export \
  -H "Content-Type: application/json" \
  -d '{"template_ids": [1, 2]}' \
  -o templates.fireform.zip

# Export all templates
curl -X POST http://localhost:8000/api/v1/templates/export \
  -H "Content-Type: application/json" \
  -d '{}' \
  -o all_templates.fireform.zip
```

### Import a template bundle

```bash
curl -X POST http://localhost:8000/api/v1/templates/import \
  -F "file=@templates.fireform.zip" \
  -F "on_conflict=rename"
```

Supported `on_conflict` strategies:

| Value | Behavior when a template with the same `name` already exists |
| --- | --- |
| `rename` (default) | Imports as a new template with ` (imported)` / ` (imported 2)` suffix |
| `skip` | Leaves the existing template untouched and lists it in `skipped` |
| `overwrite` | Updates `description`, `fields`, and PDF on the existing record while preserving its `id` |

## Validation & Security

Imports are strictly validated before any database record is committed:

- **Archive integrity**: Must be a valid ZIP archive containing `manifest.json` and only the PDF files referenced in the manifest.
- **Format & version**: `format` must be `"fireform-template-bundle"` and `version` must be `1`.
- **Path safety**: Rejects absolute paths, backslash paths, `..` traversal, symlinks, and duplicate entries.
- **Size limits**: 50 MB max compressed archive, 10 MB max per PDF, 60 MB max total uncompressed contents, 5 MB max manifest.
- **PDF verification**: Each PDF must start with `%PDF-` and match its declared `pdf_sha256` checksum.
- **Atomicity**: If database persistence fails, the transaction is rolled back and any newly written PDFs are deleted so no orphaned files remain.
