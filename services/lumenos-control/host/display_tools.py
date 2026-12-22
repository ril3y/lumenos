"""Agent-neutral Display API v1 tools. Transport credentials are never model input.
Registered local media is a separate native capability, not a side effect of show.
Keep agents/skills/lumenos-mirror/SKILL.md current when these tools change;
tests/test_control_skill.py replays its examples through these tools and the core.
"""
import re
from typing import Literal

Placement=Literal['toast','card','half','stage']
def placed(message,placement):
    if placement is None:return message
    if placement not in ('toast','card','half','stage'):raise ValueError('invalid Mirror placement')
    if 'placement'in message and message['placement']!=placement:raise ValueError('conflicting Mirror placement')
    return {**message,'placement':placement}

def identifier(value):
    if not isinstance(value,str)or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',value):raise ValueError('invalid Mirror identifier')
    return value

def register(server,client):
    @server.tool()
    def get_state()->dict:
        """Read display capabilities/status, never camera or microphone data."""
        return client.request('GET','/v1/state')
    @server.tool()
    def show(message:dict,idempotency_key:str,placement:Placement|None=None)->dict:
        """Display v1 typed data: schema/id/type/content; optional title/source/size/placement/ttl_s/replace.

        Types: text, list, image/gallery (admitted asset IDs), table, media/audio
        (registered IDs, no autoplay), notify. No HTML/JS/CSS or remote asset URL.
        Placement: toast/card/stage; half is a deprecated alias for card. New foreground
        replaces and retires previous foreground; clearing never resurrects it. Toasts
        are independent (at most three). Card is the normal ambient default; notify
        defaults toast, video stage. Request stage explicitly only for takeover.
        Lists have <=20 items; HTTPS links become QR codes. Only own IDs can replace.
        Accepted is not proof a person saw it. Reuse the same key for a retry.
        """
        return client.request('POST','/v1/show',placed(message,placement),identifier(idempotency_key))
    @server.tool()
    def notify(message:dict,idempotency_key:str,placement:Placement|None=None)->dict:
        """Show a typed notify message, e.g. {schema:1,id:'notice',type:'notify',content:{text:'Ready'}}.

        Does not wake the display or start playback. Keep the same key on retry.
        """
        return client.request('POST','/v1/notify',placed(message,placement),identifier(idempotency_key))
    @server.tool()
    def clear(id:str)->dict:
        """Dismiss this key's message ID. Cannot remove another publisher's content."""
        return client.request('DELETE','/v1/show/'+identifier(id))
