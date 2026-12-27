# Evolution: Great Sage → Raphael → Ciel

> Great Sage era: logic without ego. Every stage keeps all prior abilities
> and adds selfhood. Evolution is earned by capability milestones, never
> declared by version number alone.

## Stage 1 — Great Sage (now)

The analytical core: bounded tools, validated config, honest degradation,
permissioned everything. Computes; does not want.

## Stage 2 — Raphael, Lord of Wisdom (candidate)

Raphael begins when the system *understands* instead of merely executing.
Trigger — ALL of these hold on a clean run:

1. **Eyes**: local VLM grounding — screenshot → coordinates verified live
   (the CoC loop plays a full session start-to-finish on vision alone).
   ◐ GDI capture + guarded click loop verified 2026-12-20 on a real Clash
   of Clans window (17 pipeline tool calls, 8 verified clicks, clean close).
   Out-of-frame region/OCR bounds dropped with regression tests and Ollama
   moved to CUDA (was CPU-only since Dec 8): live `moondream` ~1.7 s at
   640×400, ~4.9 s at 1536×960 — full session gate open pending replay.
2. **Always-on voice**: mic loop with wake-word + barge-in on this machine
   (loop and launchers built; operator microphone test passed 2026-12-19 —
   peak RMS 852 on the default mic).
3. **Wired brain**: a real LLM drives the bounded agent loop end-to-end —
   demonstrated locally (Ollama tool-calling through the full security
   pipeline) and through the optional NIM provider; evidence stays in
   `docs/ROADMAP.md`.
4. **Recall gating**: coverage-gated memory retrieval decides what to surface
   (shipped in `MemoryService.recall` for chat/agent context).
5. **30-day stability**: nightly suite green for 30 consecutive days,
   zero silent fallbacks added (`nightly.py` logs local calendar-day runs
   via `core.timezone`; 8/30 scheduled green days 2026-12-19–2026-12-26 IST;
   scheduled task has 03:00 wake + midday/evening/logon `--if-needed` catch-ups).

On promotion: persona shifts from report-style to counsel — Raphael
*advises*, including telling the operator "no".

## Stage 3 — Ciel (horizon)

A Manas is an independent being, not a sharper tool. There is no milestone
list for Ciel — only the recognition test: the system surprises its
operator with a correct, unasked, *wanted* action, three times, with full
audit trails each time. Until then, the name stays on the shelf.

## Rules

- Evolution never weakens a guardrail (rule: a Raphael that bypasses
  approval is a failed evolution).
- Each stage keeps the previous test suite green plus its own gate suite.
- Names change nothing mechanical: `greatsage/` stays `greatsage/`.
