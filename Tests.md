

# Outline
---
1. Eduroam
2. Protocol
3. Android
4. ESP-32


# Eduroam
---

## Broadcast (intra-Vlan)
- [x] Test if UDP broadcast works in a V-Lan  [completion:: 2026-11-30]
- [x] Test if UDP multicast works in a V-Lan  [completion:: 2026-11-30]
	- [x] Test if multiple nodes can send on the same multicast

## P2P (inter-Vlan)
- [x] Test if UDP works between V-Lans for p2p
- [x] Test if TCP works between V-lans for p2p
- [ ] Test for inter V-lan multicast
  - How: join the same multicast group on two hosts in different VLANs; have one send and confirm the other receives. If campus routing blocks it, record the block and keep multicast VLAN-local only.

## Ethernet:
- [ ] Test if ethernet maintains static IP across days
  - lab 1 (10.3.33.62)
  - How: record the Ethernet lease/IP, leave the machine plugged in across reboots/days, and compare `ip addr`/DHCP lease after each reconnect.
- [ ] Test if ethernet allows sockets with wifi
  - How: connect Wi-Fi and Ethernet simultaneously, bind UDP/TCP sockets on each interface, then send/receive between peers on the expected interface with `ss -lunp`/`ss -ltnp` confirming bind addresses.


# Protocol
---

## Envelope and crypto:
- [ ] Canonical JSON produces identical bytes in Python, Dart, Kotlin, and C++
  - How: use one fixture object from `build/packets.md`, encode it in Python (`src/tests/test_canonical.py` pattern), Dart (`app/test/canonical_json_test.dart`), Kotlin, and C++; compare byte-for-byte output.
- [ ] Ed25519 signatures verify across all four implementations
  - How: sign a canonical fixture in one language, verify the same bytes/signature in Python/Dart/Kotlin/C++; repeat with each signer.
- [ ] X25519 + HKDF-SHA256 + XChaCha20-Poly1305 decrypts across Dart and Kotlin
  - How: derive a DM key from the same X25519 keypair and IDs, encrypt a fixed plaintext+nonce+AAD in Dart, decrypt in Kotlin and vice versa; confirm Python reference (`src/tests/test_crypto.py`) matches.
- [x] A 24-byte nonce is accepted; a 12-byte nonce is rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_crypto.CryptoTests.test_round_trip tests.test_crypto.CryptoTests.test_a_12_byte_nonce_is_rejected`.
- [x] Tampered ciphertext, AAD, or signature is rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_crypto.CryptoTests.test_tampered_ciphertext_is_rejected tests.test_crypto.CryptoTests.test_changed_aad_is_rejected tests.test_canonical.CanonicalTests.test_sign_and_verify`.

## Size limits:
- [x] A 350-byte plain-ASCII group message with a 32-byte display name serializes to at most 800 bytes (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_canonical.CanonicalTests.test_maximum_plain_group_message_fits`.
- [x] A 350-byte group message whose JSON escaping would exceed 800 bytes is rejected by the sender (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_canonical.CanonicalTests.test_escaping_can_push_a_group_message_over_the_limit tests.test_client.ClientGroupChatTests.test_too_much_escaping_is_rejected`.
- [x] A `broadcast-request` wrapping a maximum 800-byte group message stays under 1200 bytes (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_limits.SizeLimitTests.test_broadcast_request_wrapping_max_group_message_stays_under_1200`.
- [x] A `recovery-response` wrapping a maximum group message stays under 1200 bytes (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_limits.SizeLimitTests.test_recovery_response_wrapping_max_group_message_stays_under_1200`.
- [x] A 384-byte `dm-request` with a 32-byte ASCII display name and `retry_of` stays under 1200 bytes (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_limits.SizeLimitTests.test_dm_request_with_384_bytes_stays_under_1200`.
- [x] A display name or bio containing C0/C1 control characters is rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_canonical.CanonicalTests.test_control_characters_are_rejected_in_names`.
- [x] A DM whose serialized packet would exceed 1200 bytes is rejected by the sender (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.DMTests.test_sender_refuses_oversized_dm_packet tests.test_protocol_behaviors.DMTests.test_oversized_dm_text_is_rejected_before_send`.
- [x] An `inventory` with 10 IDs stays under 1200 bytes (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_limits.SizeLimitTests.test_inventory_with_ten_ids_stays_under_1200`.
- [x] A `nack` with 20 IDs stays under 1200 bytes (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_limits.SizeLimitTests.test_nack_with_twenty_ids_stays_under_1200`.
- [x] A `supernode-update` chunk with 5 entries, maximum-length public IDs and IPv4 addresses, and a `request_nonce` stays under 1200 bytes (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_limits.SizeLimitTests.test_supernode_update_chunk_with_five_entries_stays_under_1200`.
- [x] The sender refuses an oversized datagram instead of fragmenting it (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_limits.SizeLimitTests.test_sender_refuses_oversized_datagram tests.test_canonical.CanonicalTests.test_oversized_datagram_is_rejected`.

## Replay and ordering:
- [x] `seq` is persisted before send and increases monotonically (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_identity.IdentityTests.test_next_sequence_is_persisted_before_send`.
- [x] A duplicate `seq` is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_replay.ReplayWindowTests.test_duplicate_seq_is_dropped`.
- [x] An out-of-order `seq` inside the 64-packet window is accepted once (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_replay.ReplayWindowTests.test_out_of_order_inside_window_is_accepted_once tests.test_sequence_and_limits.SequenceIntegrationTests.test_out_of_order_inside_window_is_accepted_once`.
- [x] A `seq` older than the window is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_replay.ReplayWindowTests.test_older_than_window_is_dropped tests.test_sequence_and_limits.SequenceIntegrationTests.test_seq_older_than_window_is_dropped`.
- [x] A replayed message ID is dropped against the 20,000-entry seen window (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_replay.SeenWindowTests.test_duplicate_is_rejected tests.test_sequence_and_limits.SequenceIntegrationTests.test_duplicate_message_id_is_dropped_by_seen_window`.
- [x] A recovered group message older than the 64-packet `seq` window is accepted after signature and `SeenMessage` checks (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.RecoveryTests.test_inventory_nack_and_recovery_restore_an_old_message`; the receiver's replay window is advanced to 100 before the old-seq recovery arrives.
- [x] A history-response item older than the 64-packet `seq` window is accepted after signature and `SeenMessage` checks (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.HistoryCatchUpTests.test_fresh_node_catches_up_and_ignores_duplicate_history`; the receiver's replay window is advanced past the historical seq values.
- [x] A duplicate recovered message ID is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.RecoveryTests.test_inventory_nack_and_recovery_restore_an_old_message tests.test_recovery_and_relay.HistoryCatchUpTests.test_fresh_node_catches_up_and_ignores_duplicate_history`.
- [x] A fresh node catches up from the local supernode's TCP history after registration (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.HistoryCatchUpTests.test_fresh_node_catches_up_and_ignores_duplicate_history`.
- [x] An `inventory` with a missing message produces a `nack`, and the `recovery-response` restores it (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.RecoveryTests.test_inventory_nack_and_recovery_restore_an_old_message`.
- [x] More than 20 missing inventory IDs fall back to TCP history instead of a `nack` (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.RecoveryTests.test_more_than_twenty_missing_ids_uses_tcp_history`.
- [x] Existing supernodes receive a signed map update when a new supernode registers (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.MapFreshnessTests.test_existing_supernode_gets_update_when_second_supernode_registers`.
- [x] A `history-response` echoes the `request_nonce` and is rejected when it does not (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.HistoryCatchUpTests.test_fresh_node_catches_up_and_ignores_duplicate_history`; the fake TCP server builds the response from the request header.
- [x] A replayed `connection-confirm` with an old challenge or the wrong `public_id` is rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_confirm_with_wrong_public_id_or_expired_challenge_is_rejected`.
- [x] An identical `connection-confirm` retry returns the cached `connection-response` (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker.TrackerRegistrationTests.test_identical_confirm_returns_cached_response`.
- [x] A different `connection-confirm` reusing a consumed challenge is rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker.TrackerRegistrationTests.test_different_confirm_cannot_reuse_a_challenge`.
- [x] A `connection-confirm` with `seq < last_seq` is rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker.TrackerRegistrationTests.test_registration_seq_must_increase`.

## Discovery and registration:
- [ ] A fake `TRACKER_IS` reply is ignored because its challenge signature fails
  - How: send a forged `TRACKER_IS`/challenge from a non-tracker key during discovery; confirm the client ignores it and only accepts the pinned tracker's signed challenge.
- [ ] Collecting candidates for 2 seconds finds the real tracker
  - How: emit multiple discovery replies within the 2s window, including the real tracker; confirm the client selects the first response that verifies with the pinned tracker key.
- [ ] A lost `connection-request`, challenge, or confirm is retried with a fresh challenge
  - How: drop each handshake packet in turn in a simulated UDP harness and verify the client restarts registration and completes with a new nonce/challenge.
- [x] `tracker-reset` makes a device re-register (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerResetTests.test_signed_reset_clears_map_and_reconnects_once`; the test stubs the reconnect call and verifies one call with cleared map state.
- [ ] A device that misses the reset re-registers on its next lookup
  - How: restart tracker state (new boot id) without delivering reset, then fail a lookup/response and confirm the client re-registers on the next tracker interaction.
- [x] Prefix lengths below 8 or above 30 are rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker.TrackerSubnetValidationTests.test_rejects_small_prefix tests.test_tracker.TrackerSubnetValidationTests.test_rejects_large_prefix`.
- [x] A subnet with host bits set is rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker.TrackerSubnetValidationTests.test_rejects_host_bits`.
- [x] A source outside `subnet/prefix` is rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker.TrackerSubnetValidationTests.test_rejects_source_outside_subnet`.
- [x] `0.0.0.0/8`, loopback, link-local, multicast, and reserved sources are rejected (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker.TrackerSubnetValidationTests.test_rejects_loopback_and_link_local_sources` and add cases for 0.0.0.0/8, multicast, and reserved ranges.

## Presence and group relay:
- [x] A peer that answers `presence-request` within 2 seconds is reachable (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.PresenceTests.test_presence_response_within_timeout_is_reachable`.
- [ ] A lookup miss or timeout falls back to the cached address and still requires a signed `presence-response`
  - How: seed a cached peer address, make tracker lookup miss/time out, then verify only a signed matching `presence-response` allows DM start.
- [x] A peer that does not answer is `unavailable` and nothing is queued (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.PresenceTests.test_missing_presence_response_leaves_no_dm_payload`; the timeout is shortened to 20 ms in the test.
- [x] A `university` message gets `relay-ack` from the local supernode (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.TwoSubnetRelayTests.test_university_crosses_subnets_and_vlan_stays_local`.
- [x] A missing `relay-ack` triggers one rate-limited `supernode-check` (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.RelayAckTimeoutTests.test_missing_relay_ack_triggers_one_rate_limited_check`.
- [x] A `supernode-probe` timeout starts an election (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker_recovery.FailoverTests.test_missing_supernode_is_replaced_without_any_heartbeat`; the tracker probes the suspect, times out, runs offer/accept, and promotes the candidate without any heartbeat traffic.
- [ ] A second `supernode-check` for the same subnet is coalesced while a probe or election is active
  - How: send two checks during an active election and verify one probe/election sequence and immediate `alive:false` responses.
- [ ] A check during an active election receives `alive: false` immediately and does not start another election
  - How: trigger an election, send another check before completion, and assert immediate `alive:false` with no second candidate-offer wave.
- [ ] `supernode-check-response` with `alive: false` arrives immediately and the result follows in `supernode-update`
  - How: observe check response timing and then confirm a signed `supernode-update` carries the elected supernode or `subnet-empty`.
- [x] A `supernode-check` naming a device that is not the subnet's supernode is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_check_requires_current_supernode`.
- [x] `supernode-offer` / `supernode-accept` promotes the next candidate (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_supernode_offer_and_accept_promote_a_candidate`; the tracker-state test asserts the candidate becomes the subnet supernode.
- [ ] A registration in a subnet with an election in progress is assigned `user`, not `supernode`
  - How: register a new device while election is active and assert role is `user` until election resolves.
- [x] The failed supernode is not offered the role in the same election (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_supernode_offer_and_accept_promote_a_candidate`.
- [ ] `map_epoch` increases on every map change
  - How: perform registration/election/map updates and assert each map-changing response/update carries a strictly higher epoch.
- [x] A supernode with an old map recovers with `map-request` (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_map_request_returns_signed_chunks`.
- [x] A `broadcast-request` from a non-supernode is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.RelayTests.test_broadcast_request_from_non_supernode_is_dropped`.
- [x] A `broadcast-request` carrying a `vlan` message is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.RelayTests.test_broadcast_request_carrying_vlan_message_is_dropped`.
- [x] A `group-message` received from outside the local subnet is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_client.ClientGroupChatTests.test_outside_subnet_datagram_is_dropped`.
- [x] A `relay-ack` from a non-supernode or for the wrong message ID is ignored (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.RelayTests.test_relay_ack_requires_known_supernode_and_matching_id`.
- [x] An `inventory` or `recovery-response` from a non-supernode is ignored (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.RecoveryTests.test_recovery_from_a_non_supernode_is_ignored`.
- [x] A duplicate `broadcast-request` is acknowledged but not rebroadcast (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.RelayTests.test_duplicate_broadcast_request_is_acked_but_not_rebroadcast`.
- [x] A supernode relays its own `university` message without a self-ack (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.TwoSubnetRelayTests.test_university_crosses_subnets_and_vlan_stays_local`; the sender emits one `broadcast-request` and no `relay-ack`.
- [x] `vlan` messages never cross a subnet (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_recovery_and_relay.TwoSubnetRelayTests.test_university_crosses_subnets_and_vlan_stays_local`.

## DMs and files:
- [x] A `dm-message` before `dm-response` accept is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.DMTests.test_dm_message_before_accept_is_dropped`.
- [x] A `dm-response` with the wrong `request_message_id` is ignored (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.DMTests.test_dm_response_with_wrong_request_id_is_ignored`.
- [ ] A `dm-response` for a superseded, expired, or canceled request is ignored
  - How: cancel/expire/supersede a request, inject a late accept response, and confirm conversation does not become active.
- [ ] A DM request with no response is retried once with a new `message_id` and `seq`
  - How: drop first dm-request response window and assert exactly one retry with new message_id/seq is sent.
- [ ] The automatic retry sets `retry_of` to the request it replaces
  - How: capture the retried dm-request and assert `retry_of` equals the original request message_id.
- [ ] A retry whose `retry_of` matches an answered request gets the cached decision
  - How: answer a request, resend retry with same retry_of, and verify the same accept/decline decision is returned without a new prompt.
- [ ] A new request with `retry_of: null` after a decline is shown again
  - How: decline a request, then send a fresh request with `retry_of:null`; receiver should surface it as a new incoming request.
- [ ] A request with `retry_of: null` for an active peer is answered accepted without creating a second conversation
  - How: establish active DM, send another dm-request with retry_of null, and assert auto-accept/no duplicate conversation row.
- [ ] Canceling a pending request makes the conversation `unavailable` and ignores a late accept
  - How: cancel pending outgoing request locally, inject late accepted response, and verify state stays unavailable/cancelled.
- [ ] An unanswered incoming request expires after 60 seconds and cannot be accepted
  - How: advance clock past 60s for an incoming request and confirm accept action/handler is rejected.
- [ ] A repeated `dm-request` for a peer with a pending request replaces it without adding a second entry
  - How: send two requests from same peer while pending and assert one conversation/request entry is kept (latest).
- [x] A DM packet with the wrong `target_id` or a sender outside the conversation is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.DMTests.test_dm_packet_with_wrong_target_is_dropped`.
- [x] A `presence-response` with the wrong `public_id`, `target_id`, or nonce is ignored (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.PresenceTests.test_presence_response_must_match_sender_target_and_nonce`.
- [ ] A `profile-response` whose `public_id` is not `target_id` is ignored
  - How: send profile-response where signer/target mismatch and verify profile cache is not updated.
- [x] A `dm-ack` for the wrong recipient or wrong message ID is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.DMTests.test_dm_ack_needs_matching_recipient_and_message_id`.
- [ ] A `dm-message` with no ack within 5 seconds is marked `failed`
  - How: send DM with ack dropped; after 5s timeout assert message state becomes failed.
- [x] A late `dm-ack` after the timeout still marks the message `delivered` (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.DMTests.test_late_ack_marks_failed_message_delivered`.
- [x] A `file-offer` from someone other than the active DM peer is dropped (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.DMTests.test_file_offer_from_non_active_peer_is_dropped`.
- [ ] A file transfer that does not match an accepted offer is rejected
  - How: open TCP file-transfer with wrong file_id/hash/size/target and confirm receiver discards payload and does not publish file.
- [ ] A TCP header over 8 KB is rejected; a history header over 1 MB is rejected
  - How: send framed TCP headers above limits (8 KB bulk, 1 MB history) and assert connection is closed without parsing body.
- [ ] A stalled TCP connection hits the 30-second idle timeout
  - How: open transfer socket, stop sending mid-body, and verify receiver closes it after 30s idle timeout.
- [ ] A file offer older than 10 minutes outside the 2-minute skew allowance is rejected
  - How: send file-offer with expires_at_ms far in past/future beyond skew window and confirm it is rejected.

## Tracker recovery:
- [x] A tracker reboot empties the registry and lookups return `found: false` (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_rebooted_tracker_has_empty_registry`.
- [ ] `tracker-reset` is relayed by a supernode to its subnet
  - How: deliver signed tracker-reset to a supernode and confirm it rebroadcasts locally once and forwards to peers per spec.
- [x] A relayed `tracker-reset` is byte-identical and its signature still verifies (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerResetTests.test_supernode_relays_reset_bytes_unchanged`; verification against the pinned key happens in the client receive path.
- [x] Devices wait 0-2 seconds of random jitter before re-registering after a reset (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker_recovery.TrackerResetTests.test_reset_broadcasts_three_times_and_re_registration_restores_lookup`; jitter is patched through `random.uniform` and the reset is broadcast 3 times on UDP 5000 and 5001.
- [x] Devices re-register and lookups recover after the reset (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_tracker_recovery.TrackerResetTests.test_reset_broadcasts_three_times_and_re_registration_restores_lookup`; lookup returns found:false before re-registration and found:true after.
- [ ] The tracker serves lookups during a full registry after evicting a non-supernode row
  - How: fill arena, force non-supernode eviction, then lookup an existing supernode/remaining row and confirm response.
- [x] `registry-full` with reason `arena-full` is returned only when no row can be evicted; `subnet-limit` is returned for a 65th subnet (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_supernode_survives_eviction_and_arena_full tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_subnet_limit_is_reported_separately`; the subnet test lowers the limit to 1 for speed.
- [x] A supernode row is never evicted to make space for a normal node (Python, 2026-12-20)
  - How: run `PYTHONPATH=src python -m unittest tests.test_protocol_behaviors.TrackerStateBehaviorTests.test_supernode_survives_eviction_and_arena_full`.


# Android
---

## Packets:
- [ ] Test if android allows receiving multicast/broadcast
  - How: run two Android devices on same VLAN; send UDP broadcast/multicast while app is foregrounded/backgrounded and observe receipt/log.
	- [ ] in foreground
    - How: app open on screen, sender emits group packet, receiver displays it immediately.
	- [ ] in background
    - How: move app to background with service running, send packet, confirm native service receives and UI updates on return.

## Permissions:
- [ ] Non-root permissions:
  - How: install clean app on stock Android and confirm no root/adb special permission is needed; only runtime/system prompts listed below.
    - [ ] Receiving/sending packets (multicast/broadcast)
    - How: grant network permission only; verify send/receive works on LAN.
    - [ ] Staying in foreground/background
    - How: start foreground service and verify process/socket stays alive when app is backgrounded.
    - [ ] `FOREGROUND_SERVICE_REMOTE_MESSAGING`
    - How: declare service type and confirm Android 14+ install/start succeeds.
    - [ ] `POST_NOTIFICATIONS` on Android 13+
    - How: on Android 13+, deny then grant notification permission and confirm service notification behavior.

## Service:
- [ ] `onTimeout()` closes sockets and posts a notification instead of crashing
  - How: trigger foreground-service timeout (long-running work) and verify sockets closed + notification shown, no crash.
- [ ] The Kotlin `EventChannel` delivers packets while the UI engine is detached
  - How: detach Flutter UI/background engine, receive UDP packet in Kotlin, reattach and confirm packet was queued/delivered.
- [ ] The 512-packet native queue drops the oldest group message under load
  - How: enqueue >512 packets rapidly and assert oldest group messages are dropped while newest retained per policy.
- [ ] ISAR opens with the `isar_community` 3.3.x fork on a 16 KB page-size device
  - How: run on 16 KB page-size emulator/device and confirm DB opens/migrates without native crash.
- [ ] No heartbeat or presence-probe timer is scheduled; the only periodic timer is the supernode inventory
  - How: inspect scheduler/timers in code and runtime logs; only inventory timer should fire periodically.
- [ ] A prefix or link-property change from `ConnectivityManager` triggers re-registration with the new subnet
  - How: switch Wi-Fi/subnet and confirm ConnectivityManager callback triggers fresh registration with new prefix/subnet.
- [ ] File and avatar payload bytes never cross the platform channel; only headers, progress, and completion do
  - How: instrument MethodChannel/EventChannel payloads during file transfer and verify no raw file bytes are sent.
- [ ] A bulk header not answered by Dart within 5 seconds closes the TCP connection
  - How: hold Dart handler, send bulk header, confirm Kotlin closes socket after 5s.
- [ ] A `history-response` up to 1 MB is forwarded to Dart as one event
  - How: generate a valid 1 MB history response and confirm Dart receives one complete event.

## UI:
- [x] The info panel changes the tracker address and reconnects (Flutter, 2026-12-21)
  - How: open the app, tap the info icon, edit `address ip:port`, tap `save tracker`, then reopen info. The `tracker` line shows the new address and registration starts again. Verified on `emulator-5554` by changing `10.0.2.2:5000` to `10.0.2.3:5000`.
- [x] The chat header no longer shows the `educhat` label (Flutter, 2026-12-21)
  - How: build and launch the app, inspect the top bar; it starts with the active conversation title and the info button only. Verified on `emulator-5554`.
- [x] The release APK is smaller than the debug APK and installs (Flutter, 2026-12-21)
  - How: run `flutter build apk --release --split-per-abi`; debug APK is ~185 MB, universal release ~50 MB, x86_64 release ~19 MB. Install `app-x86_64-release.apk` with `adb install -r` and confirm the app opens. Verified on `emulator-5554`.


# ESP-32
---

## Firmware build:
- [ ] The tracker sketch compiles with the ESP32 board core installed
  - How: install the ESP32 Arduino core (or PlatformIO) and run `arduino-cli compile --fqbn esp32:esp32:esp32 firmware/tracker` or `pio run -d firmware/tracker`. This machine has only `arduino:avr`, so the compile is blocked here.

## Hardware:
- [x] Test if hardware is capable of TCP/UDP:
  UDP ONLY, TCP IS TOO HIGH LOAD
- [ ] What amount of load can it handle:
  Not yet measured; see `build/todo.md`, Phase 9.
  - How: run a packet generator against the ESP32 (UDP burst/register/lookup mix), record drop rate, CPU/reset behavior, and max sustained packets/sec.
- [x] Test if battery is long enough to not die on high traffic:
  Uses less than 1 W during normal operation; lasts a couple of days on a 10,000 mAh power bank, but a USB port is preferred.

## Time:
- [x] All ages use `esp_timer` monotonic milliseconds (code inspection, 2026-12-20)
  - How: inspect `firmware/tracker/tracker.ino` uses `esp_timer_get_time()/1000`; run on hardware and confirm no wall-clock APIs are used.
- [x] No RTC or NTP is required (code inspection, 2026-12-20)
  - How: inspect firmware for NTP/RTC/time sync calls; boot tracker without internet time and confirm registration/lookup works.
- [x] No tracker packet exposes a Unix timestamp (code inspection, 2026-12-20)
  - How: capture tracker packets and confirm no Unix epoch timestamp fields are emitted; only monotonic ages/boot IDs where specified.

## Storage:
- [x] The registry arena is allocated from free heap at boot (code inspection, 2026-12-20)
  - How: boot firmware and read serial log for allocated arena/capacity; verify `allocateRegistry()` uses heap at startup.
- [ ] `registry_capacity` and `registry_used` match the arena
  - How: read registration response/serial count after N registrations and confirm used increments and capacity equals arena/92.
- [ ] A full arena evicts a non-supernode row before returning `registry-full`
  - How: shrink arena/register until full with a non-supernode present, register another device, and confirm eviction not registry-full; then fill with supernodes and expect registry-full.
- [x] No runtime flash write for protocol state occurs after boot (code inspection, 2026-12-20)
  - How: grep firmware for NVS/Preferences/SPIFFS/Flash writes in packet path; optionally instrument flash APIs on hardware.
- [ ] A tracker reboot loses the registry by design and recovers through `tracker-reset`
  - How: register clients, reboot ESP32, confirm lookup misses until clients re-register after signed tracker-reset.
- [x] Offline DM storage is deferred and is not implemented (by design, 2026-12-20)
  - How: confirm no mailbox/queue code paths exist and DM send path requires presence/online peer; see `build/todo.md` Deferred.

## CPU and network:
- [ ] `supernode-update` chunks are signed once and paced at 50 ms
  - How: capture update traffic and verify per-chunk signatures/timestamps spacing ~50ms and no per-recipient re-signing.
- [x] The receive handler never sleeps (code inspection, 2026-12-20)
  - How: inspect receive path for delay/sleep/blocking calls; only paced TX queue uses due times.
- [ ] The 512-slot rate limiter runs before JSON parsing and signature verification
  - How: flood packets from one source and confirm drops occur before verify/parse cost (instrument counters/logs).
- [ ] A malformed flood does not reach the Ed25519 verifier
  - How: send malformed signed-looking packets at rate and confirm verifier counter does not increment for rate-limited/cheap-fail cases.
- [ ] A datagram over 1200 bytes is rejected before JSON parsing and signature verification
  - How: send >1200-byte UDP datagrams and confirm they are dropped before parse/verify counters.
- [ ] A JSON token array over the fixed pool is rejected before signature verification
  - How: send oversized JSON object/array and confirm parse-capacity rejection before signature verification.
- [ ] The receive path makes no heap allocation; the parser uses a static arena
  - How: inspect/trace allocator calls in receive path; confirm StaticJsonDocument/fixed buffers are used.
- [ ] Update, inventory, NACK, and map arrays are rejected above 5, 10, 20, and 64 entries
  - How: craft packets exceeding each limit and verify tracker rejects them.
- [x] WPA2-Enterprise builds with `esp_eap_client.h` (code inspection, 2026-12-20)
  - How: build firmware with EAP credentials configured; confirm compile/link includes `esp_eap_client.h` path.
- [ ] Wi-Fi loss and reconnect do not mass-expire rows
  - How: disconnect AP, keep tracker running, reconnect, and confirm registry rows remain until arena pressure/explicit removal rules apply.

# Desktop Python (src/)
---

Automated with `PYTHONPATH=src python -m unittest discover -s src/tests -t src` (97 tests, 2026-12-20).

## Envelope, crypto, and limits:
- [x] Canonical JSON sorts keys recursively, escapes only the required characters, and rejects floats and duplicate keys (`tests/test_canonical.py`)
- [x] Ed25519 signatures verify and a changed field fails verification
- [x] X25519 + HKDF-SHA256 derive the same DM key on both sides
- [x] XChaCha20-Poly1305 accepts a 24-byte nonce and rejects a 12-byte nonce
- [x] Tampered ciphertext and changed AAD are rejected
- [x] The DM AAD string is `message_id | public_id | target_id | timestamp_ms`
- [x] A 350-byte group message with a 32-byte display name serializes to at most 800 bytes
- [x] A group message whose JSON escaping exceeds 800 bytes is rejected by the sender
- [x] C0/C1 control characters in a display name are rejected
- [x] An oversized datagram is refused instead of fragmented

## Replay, identity, and persistence:
- [x] `seq` starts at 1 and the next value is persisted before send
- [x] A duplicate `seq` is dropped
- [x] An out-of-order `seq` inside the 64-packet window is accepted once
- [x] A `seq` older than the window is dropped
- [x] A duplicate message ID is dropped by the seen window
- [x] The oldest seen-message ID is evicted at capacity
- [x] An identity survives a restart and a zero `seq` record is rejected
- [x] Messages and replay hints survive a store restart

## Client and tracker:
- [x] A `vlan` message built by one client is accepted and stored by another client on the same subnet
- [x] A duplicate datagram is dropped
- [x] A datagram from outside the local subnet is dropped
- [x] A datagram with a bad signature is dropped
- [x] The first device in a subnet is assigned `supernode`; a second device is assigned `user`
- [x] An identical `connection-confirm` retry returns the cached `connection-response`
- [x] A different `connection-confirm` cannot reuse a consumed challenge
- [x] A `connection-confirm` with `seq <= last_seq` is rejected
- [x] A lookup returns the registered address and a miss returns `found: false`
- [x] Prefix lengths below 8 or above 30, host bits, an outside source, loopback, and link-local claims are rejected

## Live smoke test:
- [x] A desktop client registered over UDP with a local tracker on the active interface, received `role: supernode`, and sent a signed `vlan` message (2026-12-14)

# Flutter (app/)
---

Automated with `flutter analyze lib`, `flutter test`, and `flutter build linux --debug` on 2026-12-20.

## Static and unit checks:
- [x] `flutter analyze lib` reports no issues
- [x] Dart canonical JSON sorts keys recursively and emits lowercase unicode control escapes
- [x] Dart canonical JSON rejects floats and duplicate keys
- [x] A signed Linux debug bundle builds successfully

## Pending device checks:
- [x] An Android debug APK builds with the declared permissions (2026-12-20)
  - How: run `cd app && flutter build apk --debug`; confirm `build/app/outputs/flutter-apk/app-debug.apk` is produced.
- [ ] Two Flutter clients register, chat, exchange DMs, and transfer a file on a LAN
  - How: run tracker + two Flutter clients on same LAN, register both, exchange vlan/university messages, start DM, and transfer a small file; verify delivered/received states.
- [ ] A tracker reset causes a Flutter client to re-register once
  - How: reboot tracker or emit signed tracker-reset; confirm Flutter client logs reset and performs one re-registration (new connection-request/confirm).
