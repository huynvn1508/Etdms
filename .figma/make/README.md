# Figma Make preview

The Make preview opens the existing Etdms browser demo at `/demo/`. It serves
`mock_data/` alongside the demo so the sample-data workflow still works. It does
not start the desktop app or expose its database or configuration.

The original Make Vite starter is kept under `make-preview/` and is available at
`/make-preview/`. To work on it independently:

```sh
pnpm --dir make-preview install --frozen-lockfile
pnpm --dir make-preview dev
```

The repository's existing desktop and demo entry points are unchanged.
