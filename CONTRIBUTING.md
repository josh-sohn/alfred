# Contributing

Thanks for helping. Three things matter more than anything else here.

1. **Synthetic data only.** This repository is public. Never paste a real message, name,
   address, channel, customer, company or id into code, tests, issues, commit messages or pull
   requests, including test output. Fixtures say `"synthetic": true`, use `example.com`
   addresses, and use ids that contain `0000` (for example `C0000000001`).
2. **Run the safety check before you commit.** Enable it once per clone:

   ```sh
   git config core.hooksPath .githooks
   ```

   It runs `scripts/public-safety-check --staged`. To also catch words only you know (your
   employer, customers, colleagues), list them one per line in
   `~/.config/alfred/private-words.txt`. That file stays on your machine.
3. **No installs.** Alfred is standard-library Python 3.9 so it runs on the Python that ships
   with macOS. Do not add dependencies.

Run the tests (no account and no network needed):

```sh
python3 -m unittest discover -s tests
python3 scripts/public-safety-check
```

To add a source, add `sources/<name>/source.md` and `sources/<name>/source.json` (copy an
existing one), a synthetic fixture under `tests/fixtures/`, and a test.
