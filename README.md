# rwkv-fukibi

**RWKV-Instant** and **RWKV-Curve** scheduling from [JSchoreels/anki](https://github.com/JSchoreels/anki), packaged as an add-on for unmodified desktop Anki. See the fork's [README](https://github.com/JSchoreels/anki#readme) and [RWKV FAQ](https://github.com/JSchoreels/anki/blob/main/RWKV_FAQ.md) for how RWKV scheduling works.

## Install

Requires desktop **Anki 26.09+** (Linux / Windows / macOS) with the **v3 scheduler** and **FSRS** enabled. *Back up your collection before switching schedulers.*

1. Download `rwkv_fukibi.ankiaddon` from [Releases](../../releases).
2. In Anki: **Tools → Add-ons → Install from file…**, select the file, and restart.
3. On first start, accept the prompt to build your local RWKV state (decks show `…` while it builds in the background); adjust per-preset **RWKV-Instant** / **RWKV-Curve** / **FSRS** choices in **Deck Options**.

## Notes

- **Fork-compatible**: Deck Options, Card Info, RWKV searches & filtered decks, Statistics (native Card Retrievability RWKV series, plus compatibility with the standalone [Search Stats Extended](https://github.com/JSchoreels/Anki-Search-Stats-Extended) add-on), and efficiency comparison share the fork's settings keys.
- **Data-safe**: Never modifies notes or `revlog` directly; bulk rescheduling and ordered filtered decks are undoable, and Anki's scheduler takes over if the engine stops.
- **Limitations**: Desktop only (mobile reviews fold in on next sync); FSRS-6 only (no FSRS-7 or Dynamic DR); RWKV search terms don't apply in Rust-only Deck Options boxes. Full details in [FORK_PARITY.md](docs/FORK_PARITY.md).

## Docs & License

- [Technical Reference](docs/TECHNICAL.md) · [Fork Parity](docs/FORK_PARITY.md) · [Engine](engine/README.md)
- **GNU AGPL-3.0-or-later** ([LICENSE](LICENSE)). Code and inference from [JSchoreels/anki](https://github.com/JSchoreels/anki). Bundled model weights are **not** covered by AGPL-3.0; see [WEIGHTS-NOTICE.md](WEIGHTS-NOTICE.md).
