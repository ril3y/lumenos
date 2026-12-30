/* Copyright 2026 the LumenOS authors. SPDX-License-Identifier: MIT */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define ACK_FRAME_MAX 2048u
#define ACK_BODY_MAX 1024u
#define ACK_QUEUE_MAX 8u
#define ACK_DEADLINE_NS INT64_C(500000000)
#define ACK_SOCKET_PATH "/run/lumenos-renderer-ack"
#define ACK_PRODUCTION_URI "http://127.0.0.1:8080/ui/lumenos-ui/?kiosk=1&input=native"
#define ACK_WORLD "lumenos-renderer-receipts"
#define ACK_HANDLER "rendererReceipt"
/* This layer validates transport data, not page integrity or presentation. */
struct ack_challenge { char boot[37], control_generation[33], launch_generation[33], nonce[33]; };
bool ack_native_flag_requested(int argc, char *const argv[]);
bool ack_body_valid(const char *, size_t);
bool ack_challenge_parse(const char *, size_t, const char bridge[33], struct ack_challenge *);
bool ack_hex32(const char *);
int ack_envelope(char *, size_t, const struct ack_challenge *, const char bridge[33],
                 const char navigation[33], uint64_t counter, int64_t created_ns,
                 const char *body, size_t len);
