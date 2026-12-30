(() => {
    'use strict';
    if (window !== top || location.href !== '%s') return;
    const navigation = '%s';
    const encode = new TextEncoder();
    let ready = false;
    Object.defineProperty(globalThis, '__lumenosReceiptReady', {value: () => {
        ready = false;
        requestAnimationFrame(() => requestAnimationFrame(() => { ready = true; }));
    }});
    document.addEventListener('lumenos-renderer-ack', event => {
        if (!ready || location.href !== '%s' || typeof event.detail !== 'string' || event.detail.length > 1024) return;
        const body = encode.encode(event.detail);
        if (!body.length || body.length > 1024) return;
        const bytes = new Uint8Array(32 + body.length);
        bytes.set(encode.encode(navigation));
        bytes.set(body, 32);
        webkit.messageHandlers.%s.postMessage(bytes.buffer);
    });
})();
