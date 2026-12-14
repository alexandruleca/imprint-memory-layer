---
title: Engineering documentation
description: How Istaryo works, how to use, build and operate it, and the decisions and evidence behind it.
---

This directory is the engineering source of truth. The documentation website reads it through `site/src/content/docs`, which is a symlink to this directory. Keep YAML front matter on new Markdown pages so the site can build them. Repository-relative documentation links remain readable on GitHub; the site maps them to Starlight routes (including custom slugs) and repository source links at build time.

## How Istaryo works

**Istaryo Imprint** is the memory engine behind search, recall, ingest, learn, snapshots and restore; later mentions on a page may say Imprint for that engine alone.
Start with the [architecture overview](architecture.md), then the subsystems: [indexing and retrieval](indexing-retrieval.md), [verifiable source memory](source-memory.md), [chunking](chunking.md), [tagging](tagging.md), [embeddings](embeddings.md), [workspaces](workspaces.md) (including [multi-project source links and the unassigned conversation inbox](workspaces.md#associate-one-source-with-several-projects)), the [queue](queue.md), [sync](sync.md), [devices and portable project paths](devices.md), [secret redaction](redaction.md), [skills and personas](skills.md) and [the Board](tasks.md).

## Using it

[Installation](installation.md), the [dashboard](dashboard.md), [Artifacts](artifacts.md) that agents publish for you to look at, with [Comments](artifacts.md#comments) for you and the agents and [Public links](artifacts.md#public-links) for people without Istaryo (and the [Public link channels](public-link-channels.md) behind [Presentations](adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md), the [Demos](adr/0419-a-demo-is-a-saved-presentation-kept-as-an-artifact.md) saved from them, and visitor Comments), [MCP tools](mcp.md), the [HTTP API](api.md), [client integrations](integrations.md), [configuration](configuration.md) and [local helper models](local-models.md). Audio files: [multilingual audio ingestion](audio-ingestion.md), with local Romanian/English transcription, timestamped source reading and queued imports. Voice: the [Echo voice companion](live-voice.md), a floating hologram with push-to-talk, optional hands-free listening, streamed local speech and the local chat model. Experimental browser capture: the [Chrome extension](browser-extension.md).

## Building and operating

[Building and releases](building.md), [Docker](docker.md) (including a relay on [several instances](docker.md#several-relay-instances) that drain on shutdown), the [threat model](threat-model.md) and [nightly security scanning](security-scanning.md).

## Evidence and measurement

[Platform validation](platform-validation.md) records what was executed, on which platform, and what remains unverified. The measurements behind retrieval and model choices are in the [benchmark assessment and methodology](benchmarks.md), [local model selection](local-model-selection.md) and [context budgets and cost experiments](context-budgets.md).

The 2026-12 evaluation scores production readiness in a [scorecard](evaluation/scorecard.md), from the [engineering baseline](evaluation/baseline.md), the [memory lifecycle evaluation](evaluation/memory-lifecycle.md) at up to 100,000 memories, an [agent pilot](evaluation/agent-pilot.md) with and without Istaryo, and [reliability under faults](evaluation/reliability.md); its [log](evaluation/log.md) records every run.

## Research and experiments

Explored designs, kept because decisions cite them. They describe what was tried, not current behavior: the [voice assistant and floating avatar feasibility](voice-avatar-feasibility.md) study, the PersonaPlex memory prototype (removed, [ADR 0118](adr/0118-personaplex-prototype-removed.md)) and the [LFM2.5-Audio local voice experiment](lfm-audio-prototype.md). The voice feature that shipped is the [Echo voice companion](live-voice.md).

## Decisions and upkeep

Use the [ADR index and process](adr/README.md) for significant decisions. Update the relevant operational docs and ADR index in the same pull request. An implemented decision is recorded as accepted; a proposal is not current behavior.

Validation results belong in the change description and, for release/platform milestones, in [platform validation](platform-validation.md). Never turn an unexecuted checklist into a passing result.

## Documentation layout

Write prose one sentence per line.
Break sentences over 600 characters after a semicolon or comma, indent list continuation lines under their item, and avoid trailing double spaces.
Give growing topics their own pages and link to them from an overview.
Keep a short summary in `CLAUDE.md` for each area with a link to its page and omit running ADR-number lists.
[ADR 0310](adr/0310-documentation-uses-topic-pages-and-sentence-lines.md) records the decision.
