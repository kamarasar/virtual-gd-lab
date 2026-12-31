from __future__ import annotations

from livekit import api

from app.config import LIVEKIT_API_KEY, LIVEKIT_API_SECRET


def create_room_token(room_name: str, participant_identity: str, participant_name: str) -> str:
    """Create a LiveKit JWT scoped strictly to one audio-only GD room."""
    token = (
        api.AccessToken(api_key=LIVEKIT_API_KEY, api_secret=LIVEKIT_API_SECRET)
        .with_identity(participant_identity)
        .with_name(participant_name)
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=room_name,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=True,
            )
        )
    )
    return token.to_jwt()
