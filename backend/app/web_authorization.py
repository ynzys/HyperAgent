"""Owner-scoped repository access for authenticated Web users.

The Web identity database owns the account-to-project relation while the
runtime database owns project, conversation and run records.  Keep the join
and parent-chain checks here so Web handlers never treat a caller supplied ID
as authorization by itself.  This module is Web-only; desktop routes keep
using the runtime Store directly.
"""

from __future__ import annotations


class WebAuthorizationService:
    def __init__(self, identity_store, runtime_store) -> None:
        self._identity_store = identity_store
        self._runtime_store = runtime_store

    def project_ids(self, account_id: str) -> frozenset[str]:
        return frozenset(self._identity_store.owned_project_ids(account_id))

    def project(self, account_id: str, project_id: str):
        if self._runtime_store is None or project_id not in self.project_ids(account_id):
            return None
        try:
            return self._runtime_store.project(project_id)
        except KeyError:
            return None

    def projects(self, account_id: str, state: str) -> list[object]:
        """Query only records in the account's scope, preserving runtime order."""
        if self._runtime_store is None:
            return []
        project_ids = self.project_ids(account_id)
        scoped_query = getattr(self._runtime_store, "projects_for_ids", None)
        if scoped_query is not None:
            return scoped_query(project_ids, state)
        # Test doubles and older adapters do not necessarily expose the scoped
        # query; keep the Web boundary scoped even when using that compatibility path.
        return [project for project in self._runtime_store.projects(state) if project.id in project_ids]

    def conversation(self, account_id: str, conversation_id: str):
        if self._runtime_store is None:
            return None
        try:
            summary = self._runtime_store.conversation_summary(conversation_id)
        except KeyError:
            return None
        if summary.project_id not in self.project_ids(account_id):
            return None
        return summary

    def run(self, account_id: str, run_id: str):
        """Resolve Run ownership through its persisted Conversation parent."""
        if self._runtime_store is None:
            return None
        try:
            run = self._runtime_store.run(run_id)
            conversation = self._runtime_store.conversation_summary(run.conversation_id)
        except KeyError:
            return None
        if conversation.project_id not in self.project_ids(account_id):
            return None
        return run
