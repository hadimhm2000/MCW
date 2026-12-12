# Starter packs

Karghahyar is NOT tied to one factory. Every factory has its own org tree, request types, forms, shifts, holidays,
letterhead and limits. All of these are **data edited in admin pages** (stored in the database), never code.

A *starter pack* is only an optional set of sample data that can be loaded on first run (or never):

- `empty/`        — start from nothing; the admin builds everything in the UI.
- `tile_factory/` — the first factory's sample: org tree (from the original tree HTML), request types, demo people for tests.

The exact file format is defined by step 1.7 of Phase 1 (`load_starter_pack` command). The files here are examples:
- `tile_factory/request_types.csv` — suggested request types and responding units (edit freely).
- `tile_factory/demo_people.csv`  — FAKE people, used only in tests and demos.
- `tile_factory/forms.json`        — 11 sample forms (leave, overtime, spare part..., and the pilot feedback form), loaded as ordinary editable forms.
Nothing in this folder is required to run the app, and nothing here may be hard-coded in the source.
