"""Trusted pilot inputs. Only the object data and scripted replies come from D's bundles."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from deploybrain.agent.authority import git_blob_id
from deploybrain.agent.github import Blob, Change, Commit, Entry, Tree
from deploybrain.agent.ports import Scope
from deploybrain.contracts import AttemptKey
from deploybrain.ingestion.webhook import FailedRun
from deploybrain.observability.replay.bundle import BUNDLES_DIR, load
from deploybrain.observability.replay.ports import BundleProvider
from deploybrain.policy.allocation import AllocationPolicy

POLICY = AllocationPolicy("1001", "org/blanket-drive")
HEAD = "1" * 40
START = datetime(2026, 12, 18, 12, tzinfo=UTC)
CLOSE = START + timedelta(minutes=15)
PILOT = (
    "##[group]Run pytest\n"
    "2026-12-18T12:00:00.000Z tests/test_allocation.py:12: "
    "AssertionError: can_allocate(12, 12) returned False\n"
)


@dataclass(frozen=True)
class Fixture:
    run_id: str
    raw: str = field(default=PILOT, repr=False)
    script: str = "pilot-preview"
    start: datetime = START
    attempt: int = 1

    @property
    def key(self) -> AttemptKey:
        return AttemptKey(POLICY.repository_id, self.run_id, self.attempt)

    @property
    def incident_id(self) -> str:
        return f"offline-{POLICY.repository_id}:{self.run_id}:{self.attempt}"

    def matches(self, run: FailedRun) -> bool:
        return run.attempt == self.key and run.repo == POLICY.repo and run.head_sha == HEAD

    def read_log(self, run: FailedRun) -> str:
        if not self.matches(run):
            raise ValueError("no log for this attempt")
        return self.raw

    def adapters(self, scope: Scope):
        if self.script not in {"pilot-preview", "unread-target"}:
            raise ValueError("unknown provider script")
        bundle = load(BUNDLES_DIR / f"{self.script}.json")
        if (
            scope.attempt != self.key or scope.incident_id != self.incident_id
            or scope.head_sha != HEAD or not POLICY.applies_to(scope)
            or bundle.scope["head_sha"] != HEAD or bundle.scope["allowed_path"] != POLICY.path
            or bundle.policy != {"repo": POLICY.repo, "repository_id": POLICY.repository_id}
        ):
            raise ValueError("fixture outside pilot scope")
        return Objects(scope, bundle.source), BundleProvider(bundle.replies)


CASES = {
    "preview": Fixture("8001"),
    "unread": Fixture("8002", script="unread-target"),
    "closed": Fixture("8003", start=CLOSE),
    "low": Fixture("8004", raw="SyntaxError"),
    "unsupported": Fixture("8005", raw=(
        "2026-12-18T12:00:00Z ##[section]Run pytest\n"
        "FAILED tests/test_allocation.py::test_exact - AssertionError: can_allocate(12, 12) returned False\n"
    )),
}


class Clock:
    """Advance simulated UTC and monotonic time together, independently of host speed."""

    def __init__(self, start: datetime):
        self.start = start
        self.ms = 0

    def now(self) -> datetime:
        self.ms += 10
        return self.start + timedelta(milliseconds=self.ms)

    def monotonic(self) -> float:
        self.ms += 10
        return self.ms / 1000


class Objects:
    """Two immutable versions for the real pinned commit, tree, patch and blob checks."""

    def __init__(self, scope: Scope, source: dict):
        self.scope = scope
        self.objects = {}
        parent = source["parent_sha"]
        patch = source["diff_text"].split("\n", 2)[2]
        change = Change(POLICY.path, "modified", source["blob_id"], 1, 1, patch)
        self._version(parent, "4" * 40, "5" * 40, "6" * 40, source["parent_text"])
        self._version(HEAD, source["tree_sha"], "7" * 40, "8" * 40, source["file_text"],
                      parents=(parent,), changes=(change,), mode=source["mode"])

    def _version(self, sha, root, src, dispatch, text, *, parents=(), changes=(), mode="100644"):
        content = text.encode("utf-8")
        blob_id = git_blob_id(content)
        file = Entry("allocation.py", "blob", mode, blob_id, len(content))
        self.objects.update({
            sha: Commit(self.scope, sha, True, root, parents, changes),
            root: Tree(self.scope, root, True, (Entry("src", "tree", "040000", src),)),
            src: Tree(self.scope, src, True, (Entry("dispatch", "tree", "040000", dispatch),)),
            dispatch: Tree(self.scope, dispatch, True, (file,)),
            blob_id: Blob(self.scope, blob_id, True, len(content), content),
        })

    def get(self, kind: str, sha: str, timeout: float) -> Commit | Tree | Blob:
        return self.objects[sha]
