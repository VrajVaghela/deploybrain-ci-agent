# Contributions

## VrajVaghela · Track C · Agent and safety

| Change | Revision | Evidence |
|---|---|---|
| [Worker types](src/deploybrain/contracts.py) and [tool protocol](src/deploybrain/agent/protocol.py) | `5efbd4e` | [Input and stop handling](tests/agent/test_protocol.py) |
| [Bounded investigation](src/deploybrain/agent/) and [scripted ports](tests/agent/fakes.py) | `9d2186d` | [Correlation, candidate and handoffs](tests/agent/test_investigation.py) |
| Budget and failure tests, session and clock safeguards | `0a4c7a0`, `efe8b04` | [Limits and interruptions](tests/agent/test_limits.py) |
| [Scoped Git object reads](src/deploybrain/agent/github.py) and per-call authority | `79b8e3c` | [Pinned file and refusal cases](tests/agent/test_github_file.py) |
| [Patch verification](src/deploybrain/agent/patch.py) and executor receipt checks | `6916d12`, `9fc5857` | [Single-parent evidence](tests/agent/test_github_diff.py) and [receipt integrity](tests/agent/test_limits.py) |
| One-use [session binding](src/deploybrain/agent/ports.py) and pinned tree confirmation | `31ba0d9`, `6a42baa` | [Private receipts](tests/agent/test_investigation.py) and [tree recheck](tests/agent/test_github_diff.py) |
| [Allocation policy](src/deploybrain/policy/allocation.py), [ordered validation](src/deploybrain/policy/validation.py) and preview | `227a76a`, `d395e43`, `229d7c0` | [Change limits](tests/policy/test_changes.py) and [scripted refusals and control](tests/policy/test_validation.py) |
| [Converse messages](src/deploybrain/agent/converse.py), [meter](src/deploybrain/agent/meter.py) and [scoped provider](src/deploybrain/agent/bedrock.py) | `4f818d5`, `c399eba`, `6c87854`, `44e336b` | [Message shapes](tests/agent/test_converse.py), [reservations](tests/agent/test_meter.py) and [provider failures](tests/agent/test_bedrock.py) |
| Offline C4 integration and SDK checks | `5480373`, `b2fea41` | [Fresh sessions](tests/agent/test_bedrock_review.py) and [Botocore service definition](tests/agent/check_converse_shapes.py) |
| Synthetic [Gate B](src/deploybrain/publication/gate.py) and [read-only recovery](src/deploybrain/publication/recovery.py) | `5e133e7`, `b7bee94` | [Fresh approval](tests/publication/test_gate.py) and [exact observations](tests/publication/test_recovery.py) |
| [Draft simulation](src/deploybrain/publication/simulation.py) and conditional intent checkpoints | `7a6f5bf`, `be9ecbb`, `d135513` | [Concurrency](tests/publication/test_simulation.py), [interruptions](tests/publication/test_interruptions.py) and [read-back verification](tests/publication/test_verification.py) |

**17 December 2026 · C1** · 81 tests passed on Python 3.12.6 with pytest 8.3.4 at `efe8b04`. The [four scripted cases](README.md#run-the-offline-investigation-tests) produced one grounded candidate in one control, no file receipt in one unread challenge and zero provider requests in both blocked cases. V3 blocks and confirmed repairs per draft are N/A. There is no validator, live provider or publisher in this milestone.

**17 December 2026 · C2** · At `9fc5857`, 206 tests passed, 0 failed, 0 skipped on Python 3.12.6 with pytest 8.3.4. A separate seeded check reproduced the target text for 1,000 of 1,000 generated unified patches. The [offline adapter](README.md#pinned-evidence-handoff) issued E3 in one grounded control and withheld it in one unread challenge. One stale transport and one incomplete blob each produced a handoff with E1 only. No live transport, credential, validation or write was involved. V3 and repair rates remain N/A.

**17 December 2026 · C3** · At `229d7c0`, 314 tests passed, 0 failed, 0 skipped on Python 3.12.6 with pytest 8.3.4. Of these, 105 exercised the offline policy. A separate four-case scripted replay blocked 1/1 unread challenges at V3 and falsely blocked 0/1 grounded controls. The control preview restored one comparison with one added and one removed line. Both the cutoff and low-confidence cases made zero requests and reads. All used synthetic evidence, simulated time and in-memory ports with zero remote effects. The [review policy](README.md#candidate-review) covers one fixture and diagnostic format. No independent CI, real provider, publication or verified repair. Confirmed repairs per draft remain N/A.

**17 December 2026 · C4** · At `44e336b`, Python 3.12.6 and pytest 8.3.4 passed 426 tests including 112 new offline tests. Botocore 1.42.97 accepted eight synthetic request and response pairs. A separate six-case replay with sockets blocked produced one grounded preview, one unread V3 refusal, two blocked routes with zero calls, one timeout with unknown usage and one truncated response with no tool execution. The [offline provider](README.md#offline-bedrock-converse) used invented token counts and prices. No credentials, AWS invocation, measured service latency, publication or independent repair evidence.

**17 December 2026 · C5** · At `d135513`, Python 3.12.6 and pytest 8.3.4 passed 611 tests including 185 [publication simulations](README.md#offline-publication-simulation). Botocore 1.42.97 validated eight synthetic Converse pairs offline. In an 11-case replay with sockets blocked, preview and V3 refusal constructed zero writers. A lost draft response recovered the exact synthetic observation. Lost responses at each of the four earlier effects produced a handoff. Lease loss, cutoff and base movement after ref creation each prevented draft dispatch. A separate race test allowed one sequence for two concurrent attempts. Only process-local doubles were used. Durable fencing and integration remain open. Zero actual drafts, CI unknown, confirmed repairs per draft N/A.

**Review and demo** · Self-check completed. Team review and demo timestamp pending. Planning, implementation and tests used AI assistance.

## OmSikawat · Tracks A and B · Ingestion, infrastructure and classification

| Change | Revision | Evidence |
|---|---|---|
| [Ingestion package](src/deploybrain/ingestion/) and the project dependency manifest | `182e5db` | Health endpoint and a clean import of the shared contracts |
| [Webhook delivery](src/deploybrain/ingestion/main.py) and attempt identifiers | `11e266f` | [Extraction and ignored deliveries](tests/ingestion/test_webhook.py) |
| HMAC-SHA256 verification over the raw body, before parsing | `e76510f` | [Signature, tamper and ordering cases](tests/ingestion/test_signature.py) |
| [Run log retrieval](src/deploybrain/ingestion/github_logs.py) and whole-archive concatenation | `8ace670` | [Step preservation and unavailable archives](tests/ingestion/test_github_logs.py) |
| [Shared error window](src/deploybrain/ingestion/preprocessing.py), identical to the training cell | `337ef52` | [Pinned real-log digest](tests/ingestion/test_preprocessing.py) |
| [CleanedLog](src/deploybrain/ingestion/preprocessing.py) fitted to the worker text limit | `2b700d5` | [Worker text checks and path hints](tests/ingestion/test_cleaned_log.py) |
| [Classifier serving](src/deploybrain/ingestion/classify_route.py) against the documented vocabulary | `f83fbb1`, `fca09d8` | [Category mapping and injected logs](tests/ingestion/test_classify.py) |
| [Route construction](src/deploybrain/ingestion/classify_route.py) and the eligibility gate | `b6ceea9` | [Acceptance by `check_input` and `check_route`](tests/ingestion/test_route.py) |
| [Agent ports](src/deploybrain/ingestion/ports_impl.py): read transport, lease guard, clock, sensitivity check | `1b82938` | [Object completeness, leases and assembly](tests/ingestion/test_ports.py) |
| [S3 archival](src/deploybrain/ingestion/storage.py), delivery idempotency and the [benchmark](benchmark/run.py) | `214a1a4` | [Archive, duplicates](tests/ingestion/test_storage.py) and [scored fixtures](tests/ingestion/test_benchmark.py) |

**18 December 2026 · Ingestion** · At `214a1a4`, Python 3.12.2 and pytest 9.2.0 passed 766 tests, of which 155 cover ingestion and routing. One real failed GitHub Actions attempt flowed webhook → verified signature → 31,873-character archive → 8,438-character window → `CleanedLog` of 8,112 characters → `Route(test_failure, 0.931, eligible)`. Track C's own `check_input` and `check_route` accept that pair in a test, with no change to any Track C file. A log window exceeded the worker's 8 KiB text limit and carried byte-order marks from the archive; both are resolved when the `CleanedLog` is built, leaving the classifier's input untouched. The agent ports are live but the provider is injected, so no code here reaches AWS. Live publication, EC2 and CloudWatch remain pending.

**18 December 2026 · Classification** · The TF-IDF and LightGBM pipeline is served in process, pinned to scikit-learn 1.6.1 and LightGBM 4.7.0 — the versions it was trained with, after a newer scikit-learn unpickled it with four version warnings. The model emits ten classes, mapped onto the six documented categories; only `test_failure` and `compilation_error` are agent-eligible, at a threshold of 0.75. A log carrying an injected instruction loses its category rather than gaining the attacker's, so the reachable outcome is a handoff.

**18 December 2026 · Benchmark** · [`python -m benchmark.run`](benchmark/run.py) scores [13 real planted-bug builds](benchmark/labels.csv), one archived GitHub Actions log per failure class, through the deployed path. Routing accuracy 0.923 (12/13), agent precision 1.000 (4/4), agent coverage 0.308, mean noise reduction 71.6%. The single miss escalates an indentation error to a person: its window holds `IndentationError`, but the model assigns `DEPLOY_FAILURE` at 0.767, a class with one test example at training time. No failure was routed to the agent that should not have been. These are classification and routing measurements only; no repair is claimed, and CI remains unknown.

**Review and demo** · Self-check completed. Team review and demo timestamp pending. Planning, implementation and tests used AI assistance.
