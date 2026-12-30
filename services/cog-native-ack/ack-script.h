/* Generated from isolated-world.js; SPDX-License-Identifier: MIT */
#define ACK_SCRIPT_TEMPLATE \
"(() => {\n" \
"    'use strict';\n" \
"    if (window !== top || location.href !== '%s') return;\n" \
"    const navigation = '%s';\n" \
"    const encode = new TextEncoder();\n" \
"    let ready = false;\n" \
"    Object.defineProperty(globalThis, '__lumenosReceiptReady', {value: () => {\n" \
"        ready = false;\n" \
"        requestAnimationFrame(() => requestAnimationFrame(() => { ready = true; }));\n" \
"    }});\n" \
"    document.addEventListener('lumenos-renderer-ack', event => {\n" \
"        if (!ready || location.href !== '%s' || typeof event.detail !== 'string' || event.detail.length > 1024) return;\n" \
"        const body = encode.encode(event.detail);\n" \
"        if (!body.length || body.length > 1024) return;\n" \
"        const bytes = new Uint8Array(32 + body.length);\n" \
"        bytes.set(encode.encode(navigation));\n" \
"        bytes.set(body, 32);\n" \
"        webkit.messageHandlers.%s.postMessage(bytes.buffer);\n" \
"    });\n" \
"})();\n"
