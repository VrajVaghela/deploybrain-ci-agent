"""Optional SDK contract check. Only read Botocore's bundled service model."""

import sys
from pathlib import Path


def check() -> int:
    import botocore
    from botocore.loaders import Loader
    from botocore.model import ServiceModel
    from botocore.validate import validate_parameters

    from agent.bedrock_fakes import DIFF, FILE, FIX, offline
    from agent.fakes import INPUT
    from deploybrain.agent import investigate
    from deploybrain.contracts import Candidate

    loader = Loader(extra_search_paths=[Loader.BUILTIN_DATA_PATH], include_default_search_paths=False)
    model = ServiceModel(loader.load_service_model("bedrock-runtime", "service-2"))
    operation = model.operation_model("Converse")
    count = 0
    for replies in ((DIFF, FILE, FIX), (FILE, DIFF, FIX), (DIFF, FIX)):
        ports, client, _ = offline(*replies)
        with ports.session:
            if not isinstance(investigate(INPUT, ports), Candidate):
                raise ValueError("Synthetic sequence stopped before proposal.")
        for body, reply in zip(client.requests, replies, strict=True):
            validate_parameters(body, operation.input_shape)
            # ResponseMetadata is added by the SDK after decoding the service output.
            output = {k: v for k, v in reply.items() if k != "ResponseMetadata"}
            validate_parameters(output, operation.output_shape)
            count += 1
    print(f"Botocore {botocore.__version__} validated {count} synthetic Converse pairs offline.")
    return count


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root / "src"), str(root / "tests")]
    check()
