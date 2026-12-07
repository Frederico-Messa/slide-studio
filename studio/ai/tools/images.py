from __future__ import annotations

import base64
from threading import Event
from typing import Any, Protocol

from ...project import Project
from .. import harness
from .registry import IDENTIFIER, Tool

VARIANT = {'type': 'string', 'description': "Variant identifier; the presentation's default when omitted."}

IMAGE_TOOLS: tuple[Tool, ...] = (
    Tool('read_slide_images', 'Render one slide, including hidden slides, in both languages and receive the images in the next message. Needs a model that accepts images.', {'presentation': IDENTIFIER, 'slide': IDENTIFIER}, {'variant': VARIANT}),
    Tool('read_presentation_images', 'Render every slide, including hidden slides, in both languages and receive the images in the next message. Potentially large and costly.', {'presentation': IDENTIFIER}, {'variant': VARIANT}),
)


class SlideRenderer(Protocol):
    def slide_images(self, pid: str, variant_id: str, scope: str, slide_id: str, base_url: str, cancelled: Event, source_project: Project | None = None) -> list[tuple[str, str, bytes]]: ...


def render_images(project: Project, name: str, arguments: dict[str, str], renderer: SlideRenderer, base_url: str, cancelled: Event) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    pid = arguments['presentation']
    with project.lock:
        configurations = project.variants(pid)
        variant = arguments.get('variant', configurations['default'])
        if variant not in configurations['variants']:
            raise ValueError('Variant not found')
        slide = arguments.get('slide', '')
        if name == 'read_slide_images' and slide not in project.slide_ids(pid):
            raise ValueError('Slide not found')
    scope = 'slide' if name == 'read_slide_images' else 'presentation'
    visuals = renderer.slide_images(pid, variant, scope, slide, base_url, cancelled, source_project=project)
    reply = {'presentation': pid, 'variant': variant, 'slides': [{'language': language, 'slide': slide_id} for language, slide_id, _ in visuals], 'note': harness.message('images-follow')}
    parts = list[dict[str, Any]]()
    for language, slide_id, image in visuals:
        parts.append({'type': 'text', 'text': harness.message('rendered-slide', presentation=pid, variant=variant, language=language, slide=slide_id)})
        parts.append({'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + base64.b64encode(image).decode('ascii')}})
    return reply, parts
