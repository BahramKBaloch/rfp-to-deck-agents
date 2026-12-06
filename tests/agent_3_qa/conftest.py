"""Fixtures for the QA stage tests: a valid test bundle, and a fresh copy of it for each test to break."""

from __future__ import annotations

import copy

import bundle_factory as bf
import pytest

from rfp_engine.core.context import ArtifactBundle


@pytest.fixture(scope="module")
def clean() -> ArtifactBundle:
    return bf.build_bundle()


@pytest.fixture
def b(clean: ArtifactBundle) -> ArtifactBundle:
    return copy.deepcopy(clean)
