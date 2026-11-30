"""Hand-computed Q1 metric and eligibility checks using synthetic predictions."""

import json
import unittest

from cxr_research.evaluation.q1 import score_rows
from cxr_research.utils.errors import ContractError


def row(sample_id, task, target):
    return {"sample_id": sample_id, "task": task, "target": target,
            "images": [{"dicom_id": "synthetic-image", "width": 100, "height": 200}]}


def prediction(sample_id, task, output):
    return {"sample_id": sample_id, "task": task, "output": output}


def fake_radgraph(pairs):
    return [1.0 if hyp == ref else 0.25 for hyp, ref in pairs]


def fake_chexbert(texts):
    labels = {"Finding A": {0, 1}, "Finding B": {0, 2}, "Finding C": {1}}
    return [[int(i in labels[text]) for i in range(14)] for text in texts]


def fake_radstruc(items):
    scores = []
    for _, answer, reference, _ in items:
        if answer[0]["text"] == "Judge fails here.":
            scores.append((None, None, "judge_error"))
            continue
        logical = float(answer[0]["text"] == reference[0]["text"])
        entities = float(answer[0]["obs_entities"] == reference[0]["obs_entities"])
        scores.append((logical, entities, None))
    return scores


class Q1ScoreTests(unittest.TestCase):
    def score(self, manifest, predictions):
        return score_rows(manifest, predictions, radgraph=fake_radgraph,
                          chexbert=fake_chexbert, radstruc=fake_radstruc)

    def test_scores_six_metrics_with_task_specific_denominators(self):
        qa = {"answers": [{"text": "No right finding.", "obs_entities": ["right finding"],
                           "positiveness": "neg", "certainty": "certain", "sub_answers": []}]}
        changed = {"answers": [qa["answers"][0] | {"obs_entities": ["left finding"]}]}
        failed = {"answers": [qa["answers"][0] | {"text": "Judge fails here."}]}
        grounding = {"parts": [{"path": [0], "boxes_px": [[0, 0, 20, 40]]},
                               {"path": [0, 0], "boxes_px": [[40, 80, 60, 120]]},
                               {"path": [1], "boxes_px": [[0, 0, 0, 40]]}]}
        boxes = {"parts": [{"path": [0], "boxes": [[0, 0, 100, 200]]},
                           {"path": [0, 0], "boxes": [[0, 0, 100, 200], [50, 0, 250, 200]]}]}
        manifest = [row("r1", "findings", "Finding A"), row("r2", "findings", "Finding C"),
                    row("v1", "vqa", qa), row("v2", "vqa", qa), row("v3", "vqa", qa),
                    row("g1", "grounding", grounding)]
        predictions = [prediction("g1", "grounding", json.dumps(boxes)),
                       prediction("v3", "vqa", json.dumps(failed)),
                       prediction("r2", "findings", "  "),
                       prediction("v2", "vqa", "broken output"),
                       prediction("r1", "findings", "Finding B"),
                       prediction("v1", "vqa", json.dumps(changed))]
        scores, details = self.score(manifest, predictions)
        expected = {
            "radgraph_f1": (0.125, 2, 2, 1, 0),
            "chexbert_f1": (0.4, 2, 2, 1, 0),
            "radstrucvqa_logical_f1": (0.5, 2, 3, 1, 1),
            "radstrucvqa_entity_f1": (0.0, 2, 3, 1, 1),
            "miou": (0.25, 2, 2, 0, 0),
            "acc_at_iou_0_5": (0.5, 2, 2, 0, 0),
        }
        for name, values in expected.items():
            with self.subTest(metric=name):
                fields = ("score", "scored", "eligible", "invalid_outputs", "scorer_errors")
                self.assertEqual(tuple(scores[name][field] for field in fields), values)
        self.assertEqual(scores["miou"]["invalid_references"], 1)
        self.assertEqual(scores["chexbert_f1"]["positive_confusion"], {"tp": 1, "fp": 1, "fn": 2})
        self.assertNotEqual(scores["radstrucvqa_logical_f1"]["eligible_ids_sha256"],
                            scores["radstrucvqa_logical_f1"]["scored_ids_sha256"])
        reasons = {(item["sample_id"], item["status"]) for item in details}
        self.assertIn(("v3", "judge_error"), reasons)
        self.assertIn(("v2", "invalid_output"), reasons)

    def test_missing_grounding_parts_count_as_zero_and_reference_boxes_are_unioned(self):
        target = {"parts": [{"path": [0], "boxes_px": [[0, 0, 20, 40], [10, 0, 40, 40]]},
                            {"path": [1], "boxes_px": [[80, 80, 100, 100]]}]}
        output = {"parts": [{"path": [0], "boxes": [[0, 0, 100, 200], [50, 0, 200, 200]]}]}
        scores, _ = self.score([row("g1", "grounding", target)],
                               [prediction("g1", "grounding", json.dumps(output))])
        self.assertEqual(scores["miou"]["score"], 0.25)
        self.assertEqual(scores["miou"]["invalid_outputs"], 1)
        self.assertEqual(scores["acc_at_iou_0_5"]["score"], 0.5)

    def test_duplicate_or_cross_task_prediction_stops_scoring(self):
        manifest = [row("id", "findings", "Finding A")]
        valid = prediction("id", "findings", "Finding A")
        for predictions in ([valid, valid], [valid | {"task": "vqa"}],
                            [valid | {"sample_id": "other"}]):
            with self.subTest(predictions=predictions), self.assertRaises(ContractError):
                self.score(manifest, predictions)


if __name__ == "__main__":
    unittest.main()
