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

**17 December 2026 · C1** · 81 tests passed on Python 3.12.6 with pytest 8.3.4 at `efe8b04`. The [four scripted cases](README.md#run-the-offline-investigation-tests) produced one grounded candidate in one control, no file receipt in one unread challenge and zero provider requests in both blocked cases. V3 blocks and confirmed repairs per draft are N/A. There is no validator, live provider or publisher in this milestone.

**17 December 2026 · C2** · At `9fc5857`, 206 tests passed, 0 failed, 0 skipped on Python 3.12.6 with pytest 8.3.4. A separate seeded check reproduced the target text for 1,000 of 1,000 generated unified patches. The [offline adapter](README.md#pinned-evidence-handoff) issued E3 in one grounded control and withheld it in one unread challenge. One stale transport and one incomplete blob each produced a handoff with E1 only. No live transport, credential, validation or write was involved. V3 and repair rates remain N/A.

**17 December 2026 · C3** · At `229d7c0`, 314 tests passed, 0 failed, 0 skipped on Python 3.12.6 with pytest 8.3.4. Of these, 105 exercised the offline policy. A separate four-case scripted replay blocked 1/1 unread challenges at V3 and falsely blocked 0/1 grounded controls. The control preview restored one comparison with one added and one removed line. Both the cutoff and low-confidence cases made zero requests and reads. All used synthetic evidence, simulated time and in-memory ports with zero remote effects. The [review policy](README.md#candidate-review) covers one fixture and diagnostic format. No independent CI, real provider, publication or verified repair. Confirmed repairs per draft remain N/A.

**17 December 2026 · C4** · At `44e336b`, Python 3.12.6 and pytest 8.3.4 passed 426 tests including 112 new offline tests. Botocore 1.42.97 accepted eight synthetic request and response pairs. A separate six-case replay with sockets blocked produced one grounded preview, one unread V3 refusal, two blocked routes with zero calls, one timeout with unknown usage and one truncated response with no tool execution. The [offline provider](README.md#offline-bedrock-converse) used invented token counts and prices. No credentials, AWS invocation, measured service latency, publication or independent repair evidence.

**Review and demo** · Self-check completed. Team review and demo timestamp pending. Planning, implementation and tests used AI assistance.
