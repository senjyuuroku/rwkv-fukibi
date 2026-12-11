Most review and scheduler settings live in **Deck Options** (**FSRS → Review scheduler** and the **RWKV** section), stored in your collection under the same keys as the JSchoreels Anki fork. Model size is also selected there (**RWKV → Advanced → Model size**) and stored per local profile.

The add-on configuration keys below control desktop add-on behavior:

- `enabled` (`true`): Master switch for the add-on.
- `presets_without_a_choice_use_rwkv` (`true`): When enabled, presets that have no saved RWKV choice default to **RWKV-Instant**. When disabled (matching the fork's default), presets default to FSRS until RWKV is turned on in Deck Options.
- `deck_options_placement` (`"fork"`): Where controls appear in Deck Options.
  - `"fork"`: Placed in the same sections as the JSchoreels fork (*FSRS*, *RWKV*, *Daily Limits*, *Lapses*, *Easy Days*, *Display Order*).
  - `"addons"`: Grouped under Anki's *Add-ons* section (also used automatically as a fallback if an Anki update changes Deck Options layout).
- `answer_method` (`"auto"`): How substituted cards (cards other than the top of Anki's internal queue) are answered.
  - `"auto"`: Drops Anki's backend queue before answering while preserving a single undo step; automatically falls back to `"filtered"` if Anki ever refuses it.
  - `"filtered"`: Always answers substituted cards through a temporary single-card filtered deck named `RWKV review order (answering)`.
  - `"switch"`: Never falls back to the filtered deck.
- `full_refresh_max_age_secs` (`120`): Age in seconds after which cached predictions are treated as stale (the deck list shows `…` while refreshing, and resuming review runs a quick refresh first).
- `quick_refresh_near_target` (`512`) & `quick_refresh_lowest` (`256`): Number of near-target and lowest-recall cards refreshed synchronously during a stale-cache quick refresh.
- `full_refresh_slice` (`2048`): Number of cards queried per batch during background full-deck refreshes. Foreground picks preempt between slices.
- `always_refresh_before_next_card` (`false`): Forces a blocking full-collection refresh before every card regardless of preset settings (exact, but slow on large collections).
