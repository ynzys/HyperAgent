from app.web_model_scopes import effective_model_scope_keys, model_scope_key


def test_model_scope_key_distinguishes_same_model_from_different_profiles():
    assert model_scope_key("deepseek-profile", "deepseek-chat") != model_scope_key("qwen-profile", "deepseek-chat")


def test_bare_model_id_never_grants_access():
    bare = effective_model_scope_keys([("profile-a", ["model-a"])], ["model-a"])

    assert bare == set()


def test_exact_profile_model_scope_grants_only_that_model():
    scoped = effective_model_scope_keys(
        [("profile-a", ["model-a"]), ("profile-b", ["model-a"])],
        [model_scope_key("profile-a", "model-a")],
    )

    assert scoped == {model_scope_key("profile-a", "model-a")}


def test_scoped_grant_does_not_authorize_same_model_in_another_profile():
    allowed = effective_model_scope_keys(
        [("deepseek-profile", ["deepseek-chat"]), ("qwen-profile", ["deepseek-chat"])],
        [model_scope_key("deepseek-profile", "deepseek-chat")],
    )

    assert allowed == {model_scope_key("deepseek-profile", "deepseek-chat")}
