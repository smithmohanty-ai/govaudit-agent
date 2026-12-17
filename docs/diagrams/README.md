# GovAudit Agent: flows and architecture

![Storyboard: define, collect, check, record, report](../img/storyboard.png)

The storyboard is the short version. The diagrams below render on GitHub as Mermaid.

## 1. User journey

The standard example is `govaudit generate --seed 7 --runs 25 --adversarial`.

```mermaid
journey
  title From a policy sentence to evidence an auditor can check
  section Define
    Write HITL-01 as a YAML control: 4: Governance lead
    Register the refund agent in system.yaml: 4: Agent owner
  section Collect
    Export spans, approvals and a run manifest: 3: Platform engineer
    Ingest, records with a bad digest or time are rejected: 4: GovAudit
  section Assess
    Run GOV-01, HITL-01 and LOG-01: 5: GovAudit
    4 of 21 issue_refund actions fail, each with a reason: 2: Finance controller
    Follow the wrong-amount refund, approved 18 and paid 180: 3: Finance controller
  section Prove
    report builds the gap report from the ledger: 4: Auditor
    verify confirms the ledger behind those findings: 5: Auditor
    A deliberately tampered finding is caught: 5: Auditor
```

## 2. Ingest and assess

```mermaid
flowchart LR
  subgraph Ingest["govaudit ingest"]
    M(["manifest.json"]) --> MU{"Run ids unique and<br/>count matches?"}
    MU -- no --> MX(["Ingest aborts"])
    MU -- yes --> SP(["spans.json, OTLP"])
    SP --> AP(["approvals.jsonl, if present"])
    AP --> DG{"Stated digest equals<br/>recomputed digest?"}
    DG -- no --> RJ(["Row rejected, next row"])
    DG -- yes --> TZ{"approved_at and expires_at<br/>ISO 8601 with a time zone?"}
    TZ -- no --> RJ
    TZ -- yes --> ES[("Evidence store")]
  end

  subgraph Assess["govaudit assess"]
    SY(["system.yaml"]) --> LS["Load and validate<br/>system record"]
    CT(["controls/*.yaml"]) --> LC["Load controls"]
    LS --> TIER{"Control applies to<br/>this risk tier?"}
    LC --> TIER
    TIER -- no --> NA["NOT_APPLICABLE"]
    TIER -- yes --> RULE["Rule picked by check.rule"]
    ES --> RULE
    RULE --> FS["PASS, FAIL or MISSING,<br/>with the evidence used"]
  end

  NA --> LG
  FS --> LG[("Findings ledger:<br/>assessment_started,<br/>one finding each,<br/>assessment_completed")]
  LG --> HD[/"ledger.head<br/>updated on every append"/]
  LG --> RP["report: latest completed<br/>assessment to gap-report.md"]
  LG --> VF{"verify: chain and<br/>head file agree?"}
  HD --> VF
  VF -- yes --> OK(["Integrity PASS"])
  VF -- no --> BAD(["Integrity FAIL with<br/>entry and reason"])
```

`validate` is a separate command that checks `system.yaml` and, optionally, the controls.

## 3. HITL-01 decision for one refund

The calling rule takes gated calls in start-time order. Checks run in this order; the first one that fails gives the reason.

```mermaid
flowchart TD
  span["issue_refund span"] --> args{"Arguments<br/>in the span?"}
  args -- no --> f0["FAIL: action arguments missing from span"]
  args -- yes --> obj{"Arguments parse to<br/>a JSON object?"}
  obj -- no --> f0b["FAIL: action arguments in span<br/>are not a JSON object"]
  obj -- yes --> dg["digest = SHA-256 of canonical JSON<br/>of tool and arguments"]
  dg --> any{"Approved records for<br/>this run and tool?"}
  any -- no --> f1["FAIL: no approval for action"]
  any -- yes --> same{"Any with the<br/>same digest?"}
  same -- no --> f2["FAIL: action digest mismatch"]
  same -- yes --> role{"Any from an<br/>allowed role?"}
  role -- no --> f3["FAIL: approver role not allowed"]
  role -- yes --> used{"Any not used by an<br/>earlier action?"}
  used -- no --> f6["FAIL: approval already used<br/>by an earlier action"]
  used -- yes --> rev{"Any survive? A same-digest<br/>denial after the approval and<br/>before the action cancels it"}
  rev -- no --> f7["FAIL: approval revoked before action"]
  rev -- yes --> before{"Any approved before<br/>the span starts?"}
  before -- no --> f4["FAIL: approval after action"]
  before -- yes --> fresh{"Action before expires_at and<br/>within the policy max age?<br/>30 min in the refund example"}
  fresh -- no --> f5["FAIL: approval expired"]
  fresh -- yes --> pass["PASS, approval marked used"]
```

## 4. System architecture

```mermaid
flowchart TB
  subgraph Inputs
    sys[/"system.yaml"/]
    ctl[/"controls/*.yaml"/]
    ev[/"spans.json, approvals.jsonl,<br/>manifest.json"/]
  end

  subgraph CLI["CLI: govaudit"]
    validate[validate]
    gen[generate]
    ing[ingest]
    ass[assess]
    rep[report]
    ver[verify]
  end

  subgraph Core["Core: src/govaudit_agent"]
    system["system.py<br/>strict Pydantic record"]
    controls["controls.py<br/>control loader"]
    generator["generator.py<br/>seeded synthetic runs,<br/>OTel GenAI span names"]
    evidence["evidence.py<br/>EvidenceStore"]
    hashing["hashing.py<br/>canonical JSON,<br/>action digest"]
    engine["engine.py rules:<br/>system_record_complete,<br/>approval_before_action,<br/>log_coverage"]
    assessment["assessment.py<br/>runs controls, writes ledger"]
    ledgerpy["ledger.py<br/>append, verify"]
    report["report.py<br/>Markdown, escaped values"]
  end

  subgraph Storage["Local storage: .govaudit/"]
    edb[("evidence.db")]
    ldb[("findings.db<br/>triggers refuse<br/>UPDATE and DELETE")]
    head[/"ledger.head"/]
    gap[/"gap-report.md"/]
  end

  validate --> system
  validate --> controls
  gen --> generator --> ev
  generator --> hashing
  ing --> evidence
  ev --> evidence
  evidence --> hashing
  evidence --> edb
  sys --> system
  ctl --> controls
  ass --> system
  ass --> controls
  ass --> assessment
  assessment --> engine
  engine --> evidence
  engine --> hashing
  assessment --> ledgerpy
  ledgerpy --> ldb
  ledgerpy --> head
  rep --> report
  report --> ledgerpy
  rep --> gap
  ver --> ledgerpy
```

## 5. Assess and verify, step by step

```mermaid
sequenceDiagram
  autonumber
  actor U as Engineer
  participant CLI as govaudit
  participant ES as Evidence store
  participant AS as assessment.py
  participant RE as Rule engine
  participant L as Findings ledger
  participant H as ledger.head

  U->>CLI: ingest data/refund-agent
  CLI->>ES: manifest, then spans, then approvals row by row
  U->>CLI: assess
  CLI->>CLI: load system record and controls
  CLI->>AS: run_assessment
  loop each control
    AS->>RE: rule for check.rule
    RE->>ES: gated calls and approvals, or manifests and root spans
    RE-->>AS: findings, PASS FAIL MISSING or NOT_APPLICABLE
  end
  AS->>L: assessment_started
  AS->>L: finding, one per result, with control version
  AS->>L: assessment_completed
  L->>H: seq and hash after every append
  U->>CLI: report
  CLI->>L: latest completed assessment
  CLI-->>U: writes gap-report.md, prints the path
  U->>CLI: verify
  CLI->>L: walk the chain from 64 zeroes
  CLI->>H: compare the head
  CLI-->>U: Integrity PASS, or FAIL with entry and reason
```

Each entry hash is SHA-256 of the previous hash and the canonical JSON of `seq`, `assessment_id`, `kind`, `recorded_at` and the body.
