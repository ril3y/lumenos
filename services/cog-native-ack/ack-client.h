/* Copyright 2026 the LumenOS authors. SPDX-License-Identifier: MIT */
#pragma once
#include "ack-wire.h"
#define ACK_QUEUE_BYTES 16384u
struct ack_packet { unsigned char bytes[ACK_FRAME_MAX+4]; size_t len, sent; int64_t created; };
struct ack_client {
    int fd;
    enum { ACK_CLOSED, ACK_CONNECTING, ACK_CHALLENGE, ACK_READY } phase;
    char bridge[33];
    struct ack_challenge challenge;
    int64_t began;
    unsigned char input[ACK_FRAME_MAX+4]; size_t received;
    struct ack_packet queue[ACK_QUEUE_MAX]; unsigned count; size_t queued_bytes;
    uint64_t counter;
};
bool ack_client_start(struct ack_client *, int64_t now);
void ack_client_close(struct ack_client *);
bool ack_client_pump(struct ack_client *, int64_t now);
bool ack_client_submit(struct ack_client *, const char nav[33], const char *, size_t, int64_t now);
/* Random values are public replay bindings, never process credentials. */
bool ack_random(char out[33]);
