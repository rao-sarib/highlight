"""
Project ownership isolation.

The important property: one user must never be able to read, modify, or delete
another user's project. `get_owned_project` deliberately returns 404
(not 403) for someone else's project, so the API doesn't leak whether a given
project id exists.
"""

from __future__ import annotations

import uuid

import pytest


class TestUnauthenticatedAccess:
    def test_list_requires_a_token(self, client):
        assert client.get("/api/v1/projects/").status_code == 401

    def test_detail_requires_a_token(self, client):
        response = client.get(f"/api/v1/projects/{uuid.uuid4()}")
        assert response.status_code == 401

    def test_invalid_token_rejected(self, client):
        response = client.get(
            "/api/v1/projects/", headers={"Authorization": "Bearer not-a-real-token"}
        )
        assert response.status_code == 401

    def test_token_with_non_uuid_subject_is_401_not_500(self, client):
        """A validly-signed token whose `sub` isn't a UUID must not reach the DB."""
        from app.core.security import create_access_token

        token = create_access_token(subject="not-a-uuid")
        response = client.get(
            "/api/v1/projects/", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 401


class TestOwnerAccess:
    def test_owner_can_read_own_project(self, client, make_user, make_project):
        owner, headers = make_user()
        project = make_project(owner)

        response = client.get(f"/api/v1/projects/{project.id}", headers=headers)

        assert response.status_code == 200
        assert response.json()["id"] == str(project.id)

    def test_list_only_returns_own_projects(self, client, make_user, make_project):
        owner, headers = make_user()
        other, _ = make_user()
        make_project(owner, name="Mine")
        make_project(other, name="Theirs")

        response = client.get("/api/v1/projects/", headers=headers)

        assert response.status_code == 200
        names = [item["name"] for item in response.json()]
        assert names == ["Mine"]


class TestCrossUserAccessIsBlocked:
    def test_cannot_read_another_users_project(self, client, make_user, make_project):
        owner, _ = make_user()
        _, attacker_headers = make_user()
        project = make_project(owner)

        response = client.get(f"/api/v1/projects/{project.id}", headers=attacker_headers)

        assert response.status_code == 404

    def test_cannot_update_another_users_project(self, client, make_user, make_project):
        owner, _ = make_user()
        _, attacker_headers = make_user()
        project = make_project(owner, name="Original")

        response = client.patch(
            f"/api/v1/projects/{project.id}",
            json={"name": "Hijacked"},
            headers=attacker_headers,
        )

        assert response.status_code == 404

    def test_cannot_delete_another_users_project(
        self, client, session, make_user, make_project
    ):
        from app.models.project import Project

        owner, _ = make_user()
        _, attacker_headers = make_user()
        project = make_project(owner)

        response = client.delete(f"/api/v1/projects/{project.id}", headers=attacker_headers)

        assert response.status_code == 404
        # Still there.
        assert session.get(Project, project.id) is not None

    def test_missing_project_returns_404(self, client, make_user):
        _, headers = make_user()
        response = client.get(f"/api/v1/projects/{uuid.uuid4()}", headers=headers)
        assert response.status_code == 404


class TestTheSharedHelper:
    """`get_owned_project` used to be twelve copies, one per route module.

    They were identical, but only by luck. These tests pin the behaviour of
    the single copy, because thirty call sites now depend on it.
    """

    def test_returns_the_project_for_its_owner(self, session, make_user, make_project):
        from app.api.dependencies import get_owned_project

        owner, _ = make_user()
        project = make_project(owner)

        assert get_owned_project(session, project.id, owner.id).id == project.id

    def test_someone_elses_project_and_a_missing_one_are_indistinguishable(
        self, session, make_user, make_project
    ):
        """The anti-enumeration property, and the reason this is 404 not 403.

        If a project that exists but belongs to someone else answered 403
        while a non-existent one answered 404, the difference would confirm
        which ids are real -- a yes/no oracle over other users' data. Both
        cases must give the same status *and* the same detail.
        """
        from fastapi import HTTPException

        from app.api.dependencies import get_owned_project

        owner, _ = make_user()
        stranger, _ = make_user()
        real_project_of_someone_else = make_project(owner)

        outcomes = []
        for project_id in (real_project_of_someone_else.id, uuid.uuid4()):
            try:
                get_owned_project(session, project_id, stranger.id)
            except HTTPException as exc:
                outcomes.append((exc.status_code, exc.detail))
            else:
                raise AssertionError(f"{project_id} was not refused")

        assert outcomes[0] == (404, "Project not found")
        assert outcomes[0] == outcomes[1], (
            "an existing-but-not-yours project is distinguishable from a "
            f"missing one: {outcomes}"
        )


class TestOtherModulesRouteThroughTheHelper:
    """projects.py is covered above; the other eleven modules were not.

    This covers one of them end to end, and then checks structurally that
    none of them has gone back to keeping its own copy.
    """

    @pytest.fixture(name="content_client")
    def content_client_fixture(self, engine, session):
        """The shared `app` fixture mounts only projects_router, by design.

        This mounts content.py the same way, so a module whose call sites
        were rewritten is exercised over real HTTP rather than only through
        the helper's unit tests.
        """
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from sqlmodel import SQLModel

        from app.api.v1.content import router as content_router
        from app.db.session import get_db
        from app.models.content import Content

        # conftest creates only the tables its own tests touch. The refusal
        # below happens before any query, which is why the cross-user test
        # passes without this -- but the owner's request does go on to read
        # the table, so it has to exist.
        SQLModel.metadata.create_all(engine, tables=[Content.__table__])

        test_app = FastAPI()
        # content_router already carries prefix="/content", so this is the
        # same prefix app/main.py mounts it with.
        test_app.include_router(content_router, prefix="/api/v1")
        test_app.dependency_overrides[get_db] = lambda: session
        with TestClient(test_app) as test_client:
            yield test_client

    def test_cross_user_access_is_blocked_on_a_second_module(
        self, content_client, make_user, make_project
    ):
        owner, _ = make_user()
        _, attacker_headers = make_user()
        project = make_project(owner)

        response = content_client.get(
            f"/api/v1/content/project/{project.id}", headers=attacker_headers
        )

        assert response.status_code == 404
        assert response.json()["detail"] == "Project not found"

    def test_owner_still_reaches_the_same_endpoint(
        self, content_client, make_user, make_project
    ):
        """Guards against the refusal above passing for the wrong reason."""
        owner, headers = make_user()
        project = make_project(owner)

        response = content_client.get(
            f"/api/v1/content/project/{project.id}", headers=headers
        )

        assert response.status_code == 200

    def test_no_route_module_defines_its_own_ownership_check(self):
        """Stops the twelve copies quietly coming back.

        A fresh local helper is how this drifted in the first place, and a
        single weakened copy is an authorization hole in whichever feature
        holds it.
        """
        import ast
        import pathlib

        offenders = []
        for path in sorted(pathlib.Path("app/api/v1").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                source = ast.unparse(node)
                # "owner_id !=" rather than just "owner_id": admin.py
                # legitimately uses "Project.owner_id ==" in a WHERE clause to
                # cascade a user delete, which is not an ownership check. The
                # inequality is the shape specific to refusing a caller, so a
                # real mistake in admin.py would still be caught here.
                looks_like_an_ownership_check = (
                    "owner_id !=" in source
                    and "HTTP_404_NOT_FOUND" in source
                    and node.name != "get_owned_project"
                )
                if looks_like_an_ownership_check:
                    offenders.append(f"{path.name}:{node.lineno} {node.name}")

        assert offenders == [], (
            "these define their own project-ownership check instead of using "
            f"get_owned_project: {offenders}"
        )
