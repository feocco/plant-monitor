from pathlib import Path


def test_image_user_is_not_root() -> None:
    text = Path("Dockerfile").read_text(encoding="utf-8")
    assert "\nUSER plant\n" in text
    assert "USER root" not in text
    assert text.index("pip install") < text.index("\nUSER plant\n")
