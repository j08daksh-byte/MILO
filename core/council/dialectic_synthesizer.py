from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional


class DialecticSynthesizer:
    """Synthesizes multi-model dialectic reviews and evaluates consensus."""

    def __init__(self, default_confidence: float = 1.0) -> None:
        if not 0.0 <= default_confidence <= 1.0:
            raise ValueError("default_confidence must be between 0.0 and 1.0")
        self.default_confidence = default_confidence

    def _normalize_review(self, review: Any) -> Dict[str, Any]:
        if not isinstance(review, dict):
            raise TypeError("Each review must be a dictionary")

        verdict_raw = review.get("verdict")
        if not isinstance(verdict_raw, str) or not verdict_raw.strip():
            raise ValueError("Each review must include a non-empty string 'verdict'")
        verdict = verdict_raw.strip().lower()

        confidence = review.get("confidence", self.default_confidence)
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
            raise ValueError("Review 'confidence' must be a numeric value")
        confidence = float(confidence)
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("Review 'confidence' must be between 0.0 and 1.0")

        model = str(review.get("model", "unknown")).strip() or "unknown"

        points = review.get("points", [])
        if not isinstance(points, list):
            raise ValueError("Review 'points' must be a list")
        clean_points = [str(p).strip() for p in points if str(p).strip()]

        concerns = review.get("concerns", [])
        if not isinstance(concerns, list):
            raise ValueError("Review 'concerns' must be a list")
        clean_concerns = [str(c).strip() for c in concerns if str(c).strip()]

        return {
            "model": model,
            "verdict": verdict,
            "confidence": confidence,
            "points": clean_points,
            "concerns": clean_concerns,
        }

    def synthesize_reviews(self, reviews: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Synthesize a list of model reviews into a structured consensus report."""
        if not isinstance(reviews, list):
            raise TypeError("reviews must be a list")

        if not reviews:
            return {
                "total_reviews": 0,
                "majority_verdict": None,
                "consensus_score": 0.0,
                "consensus_reached": False,
                "verdict_distribution": {},
                "synthesized_points": [],
                "unresolved_concerns": [],
                "dissenting_models": [],
            }

        normalized = [self._normalize_review(r) for r in reviews]
        total_reviews = len(normalized)

        verdict_counts: Counter = Counter()
        verdict_weights: Dict[str, float] = defaultdict(float)
        point_counts: Counter = Counter()
        concern_counts: Counter = Counter()

        for item in normalized:
            v = item["verdict"]
            verdict_counts[v] += 1
            verdict_weights[v] += item["confidence"]
            for pt in item["points"]:
                point_counts[pt] += 1
            for cn in item["concerns"]:
                concern_counts[cn] += 1

        total_weight = sum(verdict_weights.values())
        if total_weight > 0.0:
            majority_verdict = max(
                verdict_weights.keys(),
                key=lambda k: (verdict_weights[k], verdict_counts[k]),
            )
            consensus_score = round(verdict_weights[majority_verdict] / total_weight, 4)
        else:
            majority_verdict = max(verdict_counts.keys(), key=lambda k: verdict_counts[k])
            consensus_score = round(verdict_counts[majority_verdict] / total_reviews, 4)

        dissenting_models = [
            item["model"]
            for item in normalized
            if item["verdict"] != majority_verdict
        ]

        synthesized_points = [pt for pt, _ in point_counts.most_common()]
        unresolved_concerns = [cn for cn, _ in concern_counts.most_common()]

        return {
            "total_reviews": total_reviews,
            "majority_verdict": majority_verdict,
            "consensus_score": consensus_score,
            "consensus_reached": consensus_score >= 0.8,
            "verdict_distribution": dict(verdict_counts),
            "synthesized_points": synthesized_points,
            "unresolved_concerns": unresolved_concerns,
            "dissenting_models": dissenting_models,
        }

    def has_consensus(self, reviews: List[Dict[str, Any]], threshold: float = 0.8) -> bool:
        """Return True if the reviews meet or exceed the consensus threshold."""
        if not isinstance(threshold, (int, float)) or isinstance(threshold, bool):
            raise ValueError("threshold must be a numeric value")
        if not 0.0 <= float(threshold) <= 1.0:
            raise ValueError("threshold must be between 0.0 and 1.0")

        if not reviews:
            return False

        report = self.synthesize_reviews(reviews)
        return report["consensus_score"] >= float(threshold)