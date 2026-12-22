"""Composition root: builds the object graph from settings in one place.

Tests call ``build_service`` with their own settings and injected providers.
"""

from __future__ import annotations

from supportops.adapters.fixture_data import load_fixtures
from supportops.adapters.llm.base import Classifier, Drafter, ProviderConfigError
from supportops.adapters.llm.fixture import FixtureClassifier, FixtureDrafter
from supportops.adapters.retrieval import PolicyIndex
from supportops.adapters.storage import Repository
from supportops.config import ProviderMode, Settings
from supportops.orchestration.approvals import ApprovalSigner
from supportops.orchestration.graph import SupportWorkflow, WorkflowDeps
from supportops.services.workflow_service import WorkflowService


def build_providers(settings: Settings) -> tuple[Classifier, Drafter]:
    if settings.provider is ProviderMode.FIXTURE:
        return FixtureClassifier(), FixtureDrafter()
    if settings.uses_dev_secret:
        raise ProviderConfigError("Live mode requires SUPPORTOPS_APPROVAL_SECRET to be set to a private random value")
    # Imported lazily so fixture mode never constructs a network client.
    from supportops.adapters.llm.anthropic_provider import AnthropicProvider

    provider = AnthropicProvider(settings)
    return provider, provider


def build_service(
    settings: Settings,
    classifier: Classifier | None = None,
    drafter: Drafter | None = None,
) -> WorkflowService:
    fixtures = load_fixtures(settings.fixtures_dir)
    repo = Repository(settings.app_db_path)
    if repo.counts()["tickets"] == 0:
        # Fresh runtime directory: load fixtures so the inbox is never empty.
        repo.replace_seed_data(fixtures.customers, fixtures.tickets)
    index = PolicyIndex(fixtures.policies)
    if classifier is None or drafter is None:
        default_classifier, default_drafter = build_providers(settings)
        classifier = classifier or default_classifier
        drafter = drafter or default_drafter
    workflow = SupportWorkflow(
        WorkflowDeps(settings=settings, repo=repo, index=index, classifier=classifier, drafter=drafter)
    )
    signer = ApprovalSigner(settings.approval_secret.get_secret_value())
    return WorkflowService(settings, repo, workflow, index, fixtures, signer)
