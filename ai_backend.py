"""
ai_backend.py
--------------
Handles all communication with an AI image-generation service.

Current implementation targets OpenAI's image-edit endpoint
(gpt-image-1), which takes an existing image + a text prompt and
returns a new image guided by both. This is exactly what we need for
"generate the next animation frame from the previous frame + a prompt".

Swap out `generate_next_frame` (or point OPENAI_EDIT_URL / model) if you
want to use a different provider (Stability AI, Replicate, etc.) - the
rest of the app only depends on this function's signature.
"""

import base64
import requests

OPENAI_EDIT_URL = "https://api.openai.com/v1/images/edits"


class AIBackendError(Exception):
    """Raised whenever the AI backend can't produce a frame."""
    pass


def generate_next_frame(prev_frame_path: str, prompt: str, api_key: str,
                         model: str = "gpt-image-1", size: str = "1024x1024") -> bytes:
    """
    Generate a new animation frame using the previous frame as a visual
    reference and a text prompt describing what should change.

    Args:
        prev_frame_path: path to the PNG/JPG of the previous frame.
        prompt: text description of the desired next frame / change.
        api_key: the user's OpenAI API key.
        model: image model to use.
        size: output image size.

    Returns:
        Raw PNG bytes of the newly generated frame.
    """
    if not api_key:
        raise AIBackendError("No API key configured. Open Settings and add your OpenAI API key.")
    if not prompt or not prompt.strip():
        raise AIBackendError("Please enter a prompt describing the next frame.")

    headers = {"Authorization": f"Bearer {api_key}"}

    try:
        with open(prev_frame_path, "rb") as f:
            files = {"image": ("frame.png", f, "image/png")}
            data = {
                "model": model,
                "prompt": prompt,
                "size": size,
                "n": "1",
            }
            resp = requests.post(
                OPENAI_EDIT_URL, headers=headers, files=files, data=data, timeout=120
            )
    except FileNotFoundError:
        raise AIBackendError(f"Reference frame not found: {prev_frame_path}")
    except requests.RequestException as e:
        raise AIBackendError(f"Network error contacting AI service: {e}")

    if resp.status_code != 200:
        raise AIBackendError(f"AI service error ({resp.status_code}): {resp.text[:400]}")

    try:
        payload = resp.json()
        b64_data = payload["data"][0]["b64_json"]
    except (ValueError, KeyError, IndexError):
        raise AIBackendError("Unexpected response from AI service.")

    return base64.b64decode(b64_data)
