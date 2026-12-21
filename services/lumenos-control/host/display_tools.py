"""Agent-neutral Display API v1 tools. Transport credentials are never model input.
Registered local media is a separate native capability, not a side effect of show.
"""
import re

def identifier(value):
    if not isinstance(value,str)or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',value):raise ValueError('invalid Mirror identifier')
    return value

def register(server,client):
    @server.tool()
    def get_state()->dict:
        """Read display capabilities/status, never camera or microphone data."""
        return client.request('GET','/v1/state')
    @server.tool()
    def show(message:dict,idempotency_key:str)->dict:
        """Display v1 typed data: schema/id/type/content; optional title/source/size/ttl_s/replace.

        Types: text, list, image/gallery (admitted asset IDs), table, media/audio
        (registered IDs, no autoplay), notify. No HTML/JS/CSS or remote asset URL.
        Lists have <=20 items; HTTPS links become QR codes. Only own IDs can replace.
        Accepted is not proof a person saw it. Reuse the same key for a retry.
        """
        return client.request('POST','/v1/show',message,identifier(idempotency_key))
    @server.tool()
    def notify(message:dict,idempotency_key:str)->dict:
        """Show a typed notify message, e.g. {schema:1,id:'notice',type:'notify',content:{text:'Ready'}}.

        Does not wake the display or start playback. Keep the same key on retry.
        """
        return client.request('POST','/v1/notify',message,identifier(idempotency_key))
    @server.tool()
    def clear(id:str)->dict:
        """Dismiss this key's message ID. Cannot remove another publisher's content."""
        return client.request('DELETE','/v1/show/'+identifier(id))
