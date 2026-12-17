# Contributions

## VrajVaghela · Track C · Agent and safety

| Change | Revision | Evidence |
|---|---|---|
| [Worker types](src/deploybrain/contracts.py) and [tool protocol](src/deploybrain/agent/protocol.py) | `5efbd4e` | [Input and stop handling](tests/agent/test_protocol.py) |
| [Bounded investigation](src/deploybrain/agent/) and [scripted ports](tests/agent/fakes.py) | `9d2186d` | [Correlation, candidate and handoffs](tests/agent/test_investigation.py) |
| Budget and failure tests, session and clock safeguards | `0a4c7a0`, `efe8b04` | [Limits and interruptions](tests/agent/test_limits.py) |

**17 December 2026 · C1** · 81 tests passed on Python 3.12.6 with pytest 8.3.4 at `efe8b04`. The [four scripted cases](README.md#run-the-offline-investigation-tests) produced one grounded candidate in one control, no file receipt in one unread challenge and zero provider requests in both blocked cases. V3 blocks and confirmed repairs per draft are N/A. There is no validator, live provider or publisher in this milestone.

**Review and demo** · Self-check completed. Team review and demo timestamp pending. Planning, implementation and tests used AI assistance.
