"""Host-side support for the two practice tasks that accept a JSON data artifact."""

import hashlib
import json

import verifiers.v1 as vf


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


class ReportData(vf.TaskData):
    cases: dict[str, dict]


class SeedConfig(vf.TasksetConfig):
    seed: int = 17


def report_data(name, seed, directions, cases):
    public_json = json.dumps(cases, ensure_ascii=False, sort_keys=True)
    return ReportData(
        id=f"{name}-{seed}", prompt=directions + "\n\n" + public_json, cases=cases
    )


class ReportTask(vf.Task[ReportData]):
    """A practice submission is a complete JSON artifact keyed by input case."""

    def expected_case(self, inputs: dict) -> list:
        raise NotImplementedError

    @vf.stop
    async def one_turn(self, trace: vf.Trace) -> bool:
        return trace.num_turns >= 1

    @vf.reward(weight=1)
    async def exact_report(self, trace: vf.Trace) -> float:
        # Expectations exist on the trusted host only, computed from the data on
        # this trace. An oracle error must stay outside the agent-failure path.
        try:
            expected = {k: self.expected_case(v) for k, v in self.data.cases.items()}
        except Exception as exc:
            trace.drop("verifier_error")
            raise vf.TaskError("could not compute the reference report") from exc
        trace.info["case_correct"] = dict.fromkeys(expected, False)
        try:
            raw = (trace.last_reply or "").encode("utf-8")
            trace.info["final_state_sha256"] = hashlib.sha256(raw).hexdigest()
            if len(raw) > 65536:
                return 0.0
            submitted = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
            if not isinstance(submitted, dict) or submitted.keys() != expected.keys():
                return 0.0
            # JSON encoding distinguishes integer values from booleans and floats.
            matches = {
                k: json.dumps(submitted[k], sort_keys=True)
                == json.dumps(v, sort_keys=True)
                for k, v in expected.items()
            }
        except (ValueError, RecursionError):
            return 0.0
        trace.info["case_correct"] = matches
        return float(all(matches.values()))
