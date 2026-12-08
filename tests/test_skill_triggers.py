"""Validate the offline trigger fixtures without invoking a model."""

import json
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent
SKILLS_DIR = TEST_DIR.parent / "plugins" / "my-skills" / "skills"


def test_skill_trigger_fixture_structure_and_coverage():
    cases = json.loads((TEST_DIR / "skill_triggers.json").read_text(encoding="utf-8"))
    assert isinstance(cases, list)

    skills = {path.name for path in SKILLS_DIR.iterdir() if path.is_dir()}
    assert skills
    coverage = {skill: set() for skill in skills}
    prompts = set()
    for index, case in enumerate(cases, start=1):
        assert isinstance(case, dict), index
        assert set(case) == {"skill", "should_trigger", "prompt"}, index

        skill = case["skill"]
        should_trigger = case["should_trigger"]
        prompt = case["prompt"]
        assert isinstance(skill, str) and skill in skills, (index, skill)
        assert isinstance(should_trigger, bool), index
        assert isinstance(prompt, str) and prompt.strip(), index

        normalized_prompt = prompt.strip().casefold()
        assert normalized_prompt not in prompts, (index, prompt)
        prompts.add(normalized_prompt)
        coverage[skill].add(should_trigger)

    missing = {
        skill: sorted({True, False} - labels)
        for skill, labels in coverage.items()
        if labels != {True, False}
    }
    assert not missing, f"Missing trigger labels by skill: {missing}"
