---
title: ADR 0472 — Choosing Eek Whisper in Settings downloads it
description: Eek Whisper is a choice for Echo and for recordings in both dashboards, and choosing it starts the download instead of asking for a command first.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: The optional Eek Whisper Turbo model for Echo's microphone questions, recordings and audio files.
- Amends: [ADR 0454](0454-try-eek-whisper-for-romanian-and-english.md) — how the model gets onto a device, and what Echo does until it is there
- Related:
  - [ADR 0121](0121-optional-tools-install-when-turned-on.md) (a setting that installs what it names)
  - [ADR 0178](0178-whisper-large-v3-is-the-default-transcription-model.md) (Large v3 stays the default)
  - [ADR 0182](0182-the-dashboard-has-a-simple-and-an-advanced-form.md) (settings in the simple dashboard)

## Context

ADR 0454 added Eek Whisper as a trial.
For Echo, the person had to run `python -m imprint.dictation install` before choosing it, and the simple dashboard did not list it.
On 2026-12-16 Alex asked for it as a selectable option in Settings, without a benchmark or recordings of their voice first.
Hugging Face still refuses the model's files without an account that accepted its terms: each of three files checked that day answered 401.

## Decision

Offer the model for Echo and for recordings and audio files in the advanced and the simple dashboard.
When either setting names it and its files are missing, the dashboard server downloads them in the background.
`istaryo config set` downloads them before it returns.

The choice shows the percentage, or why the download failed.
A refusal says where to request access and to set `huggingface.token`.
Setting that token, choosing the model again or starting the dashboard server tries again.

Echo hears with LFM until the files are there.
A model that is there but does not load still gives an error, as ADR 0454 decided.

LFM stays the default for Echo and Large v3 for recordings, in every language.
The plan to make Eek Whisper the default for Romanian once it wins a comparison is dropped, along with the comparison.

## Rejected alternatives

- **Making it the default for Romanian.** Every installation without a Hugging Face account would fail to transcribe Romanian.
- **Shipping our own copy of the files.** The license is MIT, but the author put the files behind terms. Publishing a copy is the person's decision to make with the author.
- **Failing Echo's questions until the download ends.** ADR 0454 expected the files before the choice. Now that the choice comes first, it would leave Echo deaf for the length of the download, or for good when Hugging Face refuses it.

## Consequences

- Choosing the model downloads about 787 MiB, which the choice says beforehand.
- A Romanian question asked during the download goes to LFM, which works in English.
- A server that starts with the model chosen and missing asks Hugging Face once.

## Invalidation conditions

- If the author opens the files, drop the mention of an account and reconsider the default for Romanian.
- If the trial ends, remove the choice and this download with it.

## Validation

On Linux x64 in WSL, `tests/test_dictation.py` covers one download for both settings, its percentage, the refusal and its text, the retry after a token and the command line, with the network replaced.
`tests/test_voice.py` covers a question heard by LFM while the model is missing.
`imprint/ui/tests/settings.spec.ts` covers the progress on the page.

Not verified: a real download from Settings, which needs an account with access, and recognition quality or speed.
