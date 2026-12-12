# Live voice calls in the TUI - design note (swarm-rcmc)

Status: design note only. No feature code in this tranche. Bead swarm-rcmc stays
open for the leader to verify, land, and only then split implementation by half.
Nothing here was live-verified: no call was placed, no device was paired, and no
pairing or token contents were read. Claim separation used throughout:

- mock: the deterministic in-process transports and fake-audio tests named in
  the test plan. Mock proves state machines and rendering, never audio.
- local render / local audio: audio played or captured on this host through
  the real SDK stack. Proves the host leg only.
- live gadget: a real call to the paired Muse with Tom speaking. Only that
  proves transcript and duration against Muse. This note claims none of it.

## 1. Decision summary

Recommended v1: muse-core owns the call; the TUI owns presentation only.

- Core (another tranche) runs one SDK VoiceCall over a private, unregistered
  direct-Link session, reusing the history reader hybrid pattern. Chat stays
  on the selected ordinary transport (service socket by default).
- The TUI never touches audio devices, pairing files, or Link sessions. It
  sends voice-call extension requests and renders core state events.
- Live audio capture and playback therefore live in the Python core process,
  because the SDK voice stack is Python (sounddevice). The Go TUI has no
  audio stack and gains none in v1.
- Wake word is explicitly out of scope. No wake-word module is vendored,
  loaded, or listened for in v1. Tom has not asked for it.

Rejected alternatives:

1. Spawn the musegadget voice-call CLI from the TUI as a subprocess. Rejected:
   cmd_voice_call wires LiveAudio and WavAudio into call.run(source, audio)
   without an on_event callback, so the CLI surfaces no transcript or call
   state a parent process could render. It also duplicates VM lookup and
   pairing reads outside the transports, gives no mute or device control,
   and mixes call prose into a piped stdout. A subprocess the TUI cannot
   observe is exactly the invisible-success shape this repo refuses.
2. Put the call on the ordinary registered chat LinkSession. Rejected for
   v1: the SDK CLI deliberately uses register_device=False, the link client
   notes duplex voice sends fail the connection if interrupted, and one
   pairing driving concurrent uses is recorded as unverified in link.py.
   A private session per call cannot disturb the chat subscription.
3. Wait for a service-socket voice op. Rejected as the only path: the socket
   has no voice op today (upstream facebookincubator/muse-gadget-sdk issue
   673, local gap swarm-erj.46). The interface below is shaped so a socket
   voice op can replace the direct leg later without TUI changes.

## 2. Measured source map (2026-12-12, this host)

Current voice-note path (not a call):

- TUI: internal/ui/model.go voiceCmd posts a WAV file (maxVoiceBytes equals
  2 MiB) via sendFunc to _ai.apothic/muse/link/voice; WaitVoice in
  internal/ui/status.go renders posting voice note. The voice test file
  covers oversize refusal before any request is made.
- Core: extensions.py ai.apothic/muse/link/voice; agent.py _ext_voice;
  link.py LinkTransport.voice, RealLinkTransport.voice calling
  session.send_voice, MockLinkTransport.voice returning a mock reply
  labelled mock.
- ServiceLinkTransport.voice returns ok false with the VOICE_GAP sentence:
  voice notes need the direct Link, tracked as swarm-erj.46. A live call
  must degrade the same way on the service transport, never as a crash.

History hybrid (the pattern voice follows):

- history.py _DirectLink opens its own direct-Link session with
  register_device=False, a private 0700 temp identity dir, invoke_slots 1,
  and a run_command that refuses every command. The ordinary path is
  untouched. sdk_names() is the single import list shared by reader and
  build gate.
- docs/design/chat-history.md records the rejected alternatives, the
  SSH-key pairing posture (0600 user-owned file via the P5b repair, token
  never copied or printed), and degradation with reasons. Voice inherits
  all of it verbatim; see section 8 below.

Installed SDK voice stack (/opt/musegadget/venv, musegadget 0.1.0):

- voice_call.py (975 lines): class VoiceCall takes session, device_id,
  thread_id None by default, half_duplex True, mic_threshold 0,
  idle_timeout 45 seconds, overall_timeout 300 seconds, ready_timeout 35
  seconds, cleanup_timeout 10 seconds, speech_timeout None, on_event None.
  run(source, output, realtime_input=False) returns a termination reason
  string. It carries started_at (UTC), call_id, a ready event,
  cleanup_error, and held. barge_in() fences interrupted audio and cancels
  agent work best-effort.
- VoiceEvent union: ResponseStarted, TranscriptDelta, TranscriptDone,
  ResponseDone, AudioChunk, Working, PlaybackFlushed. Transcript events
  come only from response.output_audio_transcript.delta and .done: they
  are the words Muse speaks. Caller audio goes out as
  input_audio_buffer.append frames with send_timestamp_ms; speech_started
  only updates activity. No caller-transcript event exists (gap G2).
- voice_audio.py: WavAudio (strict PCM16LE mono 24 kHz files) and
  LiveAudio (sounddevice over PortAudio, 40 ms callbacks, native 24 kHz
  or 48 kHz with in-process resampling, bounded queues). LiveAudio takes
  no device arguments: it uses PortAudio defaults and raises OSError
  naming a device that supports neither 24 nor 48 kHz, or RuntimeError
  saying live audio requires musegadget[voice] and PortAudio when
  sounddevice is absent. frames() and write() always speak 24 kHz PCM16
  mono.
- voice_gate.py: ReplyGate for half-duplex holding and fencing. Provider
  hold arrives as hatch.voice.switch_input_hold and sets VoiceCall.held.
- rtc/ (join.py, media.py, opus.py, rtp.py, srtp.py, stun.py) is imported
  by video_call.py (VideoCall) only. voice_call.py imports noise,
  streaming, and voice_gate only. An audio-only call needs no rtc closure.
- wakeword.py, wakeword_input.py, wakeword_check.py exist in the installed
  SDK. Out of scope; not vendored for v1 (decision D6 below).
- CLI: musegadget voice-call help exits 0. It requires an exact vm-id
  match, --live or both WAV paths, register_device=False, a
  DeviceDescription named Muse voice, half-duplex unless --full-duplex,
  and it suppresses websockets debug logging because it can include the
  Authorization header. Its help warns a call may replace another call.
- service.py dispatches only subscribe_chat and muse_name ops. No voice
  op exists on the socket.

Vendored bundle boundary (the release wheel today):

- muse-core/src/muse_core/_vendor/musegadget/ contains link_client.py,
  tls.py, muse_api.py, server_hosts.py, streaming.py, identity.py, noise/,
  fileops.py, commands.py, device_guide.py, executor.py, reaper.py,
  config.py. PROVENANCE.json pins upstream commit 11995aab dated
  2026-11-30, omissions measured 2026-12-09. voice_call.py,
  voice_audio.py, voice_gate.py, rtc/, wakeword files, cli.py, service.py
  are NOT copied; not_copied declares only the service data files.
- pyproject.toml declares cryptography and websockets for the vendored
  Noise stack. The SDK metadata declares a voice extra requiring
  sounddevice above 0.5 and below 1. muse-core declares no sounddevice.
- Measured on this host: the venv python imports numpy 2.2.4 but
  sounddevice raises ModuleNotFoundError. So even the installed CLI live
  path cannot open audio here until the voice extra is installed into
  whichever interpreter runs muse-core, plus a PortAudio system library
  to be verified at implementation time, not assumed now.
- Host audio tools exist (names and exit codes only): pactl, wpctl,
  pw-cli, pw-record, pw-play, arecord, aplay all resolve; pactl info
  exits 0 and wpctl status exits 0. No device names are recorded here.

LinkSession surfaces usable from core (vendored link_client.py):

- request(method, path, body, service daemon or gadget): buffered JSON;
  VoiceCall uses it for call media-endpoint, join, realtime, and end-call
  paths, and stream_request for duplex audio.
- stream_tts(message_id) and send_voice(wav, session_id, message) serve
  the existing voice-note path and stay untouched by v1.
- surfaces.py LINK_PATHS already lists the four call paths plus both TTS
  aliases; SOCKET_OPS is message, subscribe_chat, muse_name.

TUI machinery the call reuses, no parallel system:

- internal/ui/motion.go: the one Motion engine (signals, tick, tiers,
  reduced-motion). internal/ui/status.go Wait grammar. internal/acp/
  procgroup.go: Setpgid plus Kill(-pid) group teardown for the core.
- internal/ui/mouse.go: Region kinds with clickKeyPaths; every clickable
  must name a keyboard path, enforced by a parity test.
- internal/ui/conversation_components.go Bubble, render.go userSay and
  museSay, model.go sendFunc and sender seams, acp/client.go update
  dispatch for session update notifications.
- internal/ui/wizard_keys.go screenKeyTable asserts handlers against
  declared keys; new call keys join the table, they are not ad hoc.

## 3. Core vs TUI split (decision)

Core owns: pairing and VM reads (history posture), the private
LinkSession, VoiceCall, LiveAudio, the call state machine, mute gating
of frames, device enumeration for display, and call teardown. Exposed
over ACP extensions under ai.apothic/muse/link/voice-call/: start, end,
mute, unmute, devices, state. State and transcript stream back as
session update notifications with voice-specific kinds (voice_state,
voice_transcript_delta, voice_transcript_done, voice_error); the TUI
client dispatch gains cases for them. No extension method returns
success the core has not observed: start returns ringing only after
the driver accepts the request, never live optimistically.

TUI owns: the call strip and its rendering, slash commands for call
start, end, mute, unmute, devices, keyboard and mouse controls,
transcript bubbles, animation from core counters, and honest error
presentation using the Notice anatomy: what failed, why, what to do,
and what was not changed. The TUI never opens audio devices and never
reads pairing state; link/status stays the only transport truth it
renders alongside the call strip.

Transports: on mock, voice-call runs the same driver against scripted
fake audio and is labelled mock in every frame. On service, start
answers the VOICE_GAP-shaped sentence (direct Link needed, upstream
issue 673) and draws no call. On real, the private direct session
carries the call while chat keeps its selected transport. The direct
leg is capability-gated by one import list (history sdk_names
precedent, extended not duplicated).

## 4. Lifecycle states and ownership

States: idle, ringing, connecting, live, muted, ended, error. The core
driver is the only writer of transitions; the TUI mirrors core events.

- idle: no driver call exists. TUI shows Start call. Core reports
  capability on state and devices queries.
- ringing: start accepted; driver resolving the VM and opening the
  private LinkSession, waiting on transport-ready (SDK stage timeout
  35 seconds). Owner: core driver. TUI shows an animated ringing strip
  from motion ticks.
- connecting: LinkSession transport-ready; VoiceCall.run entered and
  waiting for the call readiness event (another SDK 35 second stage).
  Owner: core driver.
- live: readiness observed; audio frames flowing both ways. Duration
  runs from core counters (section 6). Owner: core driver, events only.
- muted: live substate, not a separate transport phase. User mute and
  provider hold both land here but keep distinct reasons: user-muted
  (core source wrapper discards capture frames, playback continues) vs
  provider-held (VoiceCall.held from switch_input_hold; half-duplex gate
  during Muse speech reports as Muse is speaking, not as failure).
  Owner: core for user mute, provider via SDK for hold; TUI labels
  honestly.
- ended: VoiceCall.run returned its reason (remote stop, idle timeout
  45 seconds, overall timeout 300 seconds, EOF, local cancel) after
  cleanup. Owner: core driver publishes reason plus measured duration;
  TUI seals bubbles.
- error: any observed failure (capability, pairing, VM lookup,
  transport or readiness timeout, audio open failure, cleanup_error).
  Owner: core publishes the sentence; TUI renders the error anatomy.
  Error is a state with content, never a frozen spinner.

Single-flight rule (decision D3): one active call per core process. A
second start while ringing, connecting, live, or muted is refused with
a sentence naming the active call; the SDK CLI may-replace semantics
are not adopted silently. Remote stop (session_control stop) ends the
call through the same ended path.

## 5. Controls: keyboard and mouse parity

Primary controls are the existing slash-command seam (the runVoiceCmd
pattern in model.go): /call start, /call end, /call mute, /call unmute,
/call devices. They work from any panel because they live on Model,
not on a surface.

The call strip (above the composer in the Chats shell, never a new
rail surface in v1) carries: state label, duration, Start and End
button, Mute toggle, and a Devices affordance visible when idle or in
error. Every button is a mouse Region whose clickKeyPaths entry names
its slash or key equivalent, and the mouse parity test covers it.
Clicking mirrors the key path; a click never invents a second
behaviour.

Panel-local keys follow the relay-panel precedent only while a call
panel holds focus (m for mute toggle, Esc to leave focus without
ending the call). No bare-letter keys are stolen from the composer.
Any new chord joins the wizard_keys screenKeyTable in the same
change. Reduced-motion tiers freeze glyphs, never state text.

## 6. Animation, duration, and counters

Animation runs on the existing Motion engine (a voice-call pulse
signal joins it; no second timer is created). Ringing and connecting
pulse, live shows a speaking and working pulse driven by core Working
events, muted is still. Duration is measured, not drawn from the wall
clock: the driver sends elapsed_ms computed from its monotonic call
start (VoiceCall carries started_at plus run pacing; the driver keeps
the monotonic origin and the final reason instant). The TUI renders
mm:ss from those counters and freezes at the ended value. A frame
that cannot tick because no event arrived says connecting (or its
last core state), never live.

## 7. Transcript: source, bubbles, restored context

- Muse words: TranscriptDelta appends to the in-progress assistant
  bubble (conversation_components Bubble, muse role); TranscriptDone
  seals it under its response_id so a late delta cannot reopen a
  sealed bubble. Held words from the reply gate follow SDK ordering;
  the TUI shows only what core forwards, in arrival order.
- Caller words: GAP G2. The SDK emits no caller-transcript event. v1
  therefore draws the caller side honestly as activity, not words: a
  user bubble placeholder seeded at speech_started and updated with
  voiced duration from core frame counters, labelled speaking with no
  transcript yet. Inventing words the SDK never sent is forbidden. If
  the live check (section 13) proves chat history persists caller
  voice turns, restored context after reload comes from that
  deterministic read, deduped by message identity where present;
  live-only caller placeholders are then replaced by history on load,
  never duplicated.
- Restored context: on session load, history remains authoritative for
  what Muse persisted. Call bubbles are live-session rendering; the
  strip notes when a replayed turn came from history vs this call.
  Post-call, an optional refresh via link/history_state names its
  source through the existing provenance plumbing, so nobody mistakes
  a buffer for stored history.

## 8. Pairing and permission posture

Identical to history, because it is the same file and the same
decision: the operator pairs alone with musegadget pair; no lane
pairs, copies, or prints the token. The driver reads pairing only
through the history reader route (P5b-repaired, user-readable, 0600):
PermissionError degrades to the repair sentence, missing pairing to
run musegadget pair first. Identity is private and unregistered (temp
0700 dir), run_command refuses all device commands, websockets debug
logging stays suppressed for credentialed calls (CLI precedent: it
can leak the Authorization header), and no audio, transcript, or
device content is logged. Audio device permission failures (busy,
denied by PipeWire or PortAudio) surface as core sentences in section
9, with the OS error class named and no device contents beyond the
name the user is asked to choose from.

## 9. Honest error shapes

Every failure is a core sentence rendered through the TUI Notice
anatomy; no silent fallback, no empty panel, no claimed live state:

- sounddevice missing: the live-audio sentence requires musegadget
  voice extra and PortAudio (measured on this host venv today). What
  to do: install the voice extra into the core interpreter. Nothing
  was sent.
- no microphone or no speaker: SDK OSError forms (microphone NAME
  supports neither 24 kHz nor 48 kHz, native rate shown) or a
  none-enumerated query. What to do: connect a device or choose the
  OS default sound input or output. The call did not start.
- permission denied: pairing unreadable (history sentence reuse) or
  PortAudio or PipeWire device denial class. What to do: approve the
  launch repair or free the device. No audio was captured.
- transport: VM lookup failure, transport-ready or readiness timeout
  (35 second stages), remote stop before ready, cleanup_error after
  run, media drain incomplete. Each names its stage; cleanup failures
  say the call ended but cleanup reported an error, with flags the
  SDK already carries.
- unsupported transport: service socket answers the VOICE_GAP
  sentence; mock answers mock-labelled state. Neither is an ACP
  error.
- device selection (decision D1): v1 enumerates via core (sounddevice
  query through the driver seam) and uses OS defaults, because
  LiveAudio accepts no device arguments. The Devices view lists names
  plus which is default and says selection follows the OS default
  until LiveAudio grows device parameters. If enumeration itself
  fails, the sentence says so and Start stays honest-idle.

## 10. Panel-switch survival and teardown

- Call state lives on Model and in the core driver, not in Surfaces.
  Switching rail panels (alt plus key, Esc, mouse rail clicks) never
  starts, stops, or freezes a call; the strip renders in the shell
  regardless of the open surface. Opening the Chats surface is how
  the transcript is read.
- Switching chats or sessions ends the call first (local stop reason,
  bubbles sealed) because transcripts belong to a session; the strip
  asks by ending, never by silently moving a call across chats.
- Teardown is a process-group story only at the core boundary: the
  TUI ends the call by extension request and awaits the ended event;
  the driver cancels VoiceCall.run, honours cleanup_timeout (10
  seconds), stops the private LinkSession, and closes LiveAudio
  streams. App quit goes through the existing lifecycle: end call,
  then core shutdown; the supervisor procgroup (Setpgid, Kill(-pid))
  remains the last resort it already is for the core. The TUI never
  signals audio processes by name, because in v1 there are none
  outside the core.
- Half-duplex is the default (SDK): while Muse speaks, capture is
  gated (ReplyGate) and the strip says Muse is speaking. Full-duplex
  follows the CLI --full-duplex precedent and is labelled use
  headphones; it is a driver option surfaced as a strip toggle only
  if D5 lands that way, never a silent default flip.

## 11. Files to touch, by half

muse-core (implementation tranche, not this note):

- NEW vendored copies under _vendor/musegadget/: voice_call.py,
  voice_audio.py, voice_gate.py, verbatim; PROVENANCE.json copied list
  and sha256 entries updated in the same commit; sdk.py gains a voice
  part (MODULE_NAMES and PART_NAMES) so the seam gate measures it.
  rtc/ is not copied: audio-only VoiceCall does not import it (measured
  imports above).
- pyproject.toml: sounddevice dep joins dependencies (mirrors the SDK
  voice extra floor and ceiling). PortAudio is a system prerequisite
  the status sentence names, not a wheel dependency.
- NEW src/muse_core/voice.py: VoiceCallDriver (state machine, private
  LinkSession built like history _DirectLink, VM selection per D4,
  LiveAudio factory seam, mute source wrapper, event mapping to
  notifications, capability reusing the one import list).
- history.py sdk_names extended once with voice names only if the gate
  needs them there; otherwise voice.py owns its list (preferred: one
  list per reader, shared only where both truly import).
- link.py: LinkTransport gains voice-call primitives whose default
  answers unsupported (voice precedent). RealLinkTransport does not
  host the call on its chat session (section 1); service answers the
  gap sentence; mock runs the driver over scripted fakes.
- extensions.py: voice-call start, end, mute, unmute, devices, state
  under ai.apothic/muse/link/voice-call/. agent.py: handlers, driver
  task ownership, shutdown and new-session ending, session update
  voice notifications.
- surfaces.py: a voice entry answered via the new methods when the
  direct capability imports, unsupported with evidence otherwise;
  CHECKED line re-dated at implementation. config.py: optional
  --voice-check capability gate mirroring --history-check (recommended).
- tests: NEW tests/test_voice_call.py; extend bundled sdk, sdk seam,
  declared dependencies, surfaces, service link (sentence arm), and
  core ping fakes.

muse-tui (implementation tranche, not this note):

- NEW internal/ui/voice_call.go: call state mirror, /call commands,
  strip and devices rendering, transcript-to-bubble feed, error
  anatomy wiring.
- internal/ui/model.go: call fields on Model, command dispatch, voice
  update message handling, session-switch ending. internal/ui/shell.go:
  strip placement above the composer across surfaces.
- internal/ui/status.go: a WaitCall kind (pulse plus duration segment);
  WaitVoice keeps meaning voice note upload, unchanged and
  golden-pinned.
- internal/ui/motion.go: call pulse signal on the one engine (only if
  the renderer needs a distinct cadence; reuse pulse otherwise).
- internal/ui/mouse.go: Region kinds for start, end, mute, devices
  with clickKeyPaths entries. internal/ui/wizard_keys.go: key table
  rows.
- conversation_components.go and render.go: Bubble reuse for Muse
  transcript (sealed on done) and caller speaking placeholders.
- internal/acp/client.go: dispatchUpdate cases for the voice kinds
  into typed Update fields. No new rail surface in v1 (section 5).
- tests and goldens: NEW internal/ui/voice_call_test.go; state frames
  (idle, ringing, connecting, live, muted, ended, error), transcript
  delta and done, no-mic and gap sentences, across mono, 16, 256, and
  truecolor testdata tiers; mouse parity and reduced-motion cases
  beside existing suites.

Protocol: a two-half round trip only in the ordinary sense (core
extensions plus TUI client in lockstep versions). No ACP fork:
everything rides ai.apothic/muse extensions and session update
notifications.

## 12. Deterministic tests (fake transport, fake audio)

- Core driver over a fake LinkSession and in-memory fake audio source
  and output (WavAudio-shaped seams): ringing to connecting to live to
  ended transitions, transcript delta and done ordering and sealing,
  user mute drops capture frames while playback continues, provider
  hold labels muted distinctly, second start refused, remote stop,
  idle and overall timeouts via injected clocks, cleanup_error
  surfacing, no-mic, no-speaker, and permission sentences,
  service-transport gap sentence, mock labelling. No test opens a
  real device or reads a real pairing.
- Seam gates: bundled voice part imports in the wheel env (the
  failure this host already exhibits for sounddevice must redden a
  test, not a user); PROVENANCE hashes match copied files; declared
  deps include sounddevice; surfaces answers match transport
  capability per transport.
- TUI: goldens per state and tier; delta-then-done bubble sealing;
  duration rendering from injected counters (fake clock, no sleeps);
  panel-switch survival (state unchanged across alt-key walks);
  session-switch ends call; mouse and keyboard parity; reduced-motion
  frame still animates state text changes. Existing voice-note
  goldens (WaitVoice posting voice note) must not move.

## 13. Live verification plan (requires Tom speaking)

Preconditions, stated plainly: Tom pairs the gadget himself (no lane
can); the voice extra (sounddevice plus PortAudio) is installed into
the exact interpreter the shipped core runs; a mic and speaker are
the OS defaults. Until those hold, every live claim is blocked and
the TUI must say which one is missing. Steps when they hold:

1. Start via /call start with Tom at the microphone. Evidence: strip
   ringing to connecting to live transitions, duration ticking from
   core counters, Muse greeting audible (local audio leg).
2. Tom speaks a sentence. Evidence: caller speaking placeholder with
   voiced duration, Muse reply transcript bubbles sealing on done.
   Plainly: transcript and duration proof against Muse cannot be
   obtained without Tom speaking; a silent call proves transport only.
3. Mute check: Tom speaks while muted; Muse must not answer that
   speech. Unmute and confirm the next sentence lands. Provider-hold
   labelling observed during Muse speech (half-duplex default).
4. Panel-switch walk during the call (Devices, Spaces, Chats): strip
   and duration persist; ending returns via the strip or /call end.
5. Post-call: reload the chat (history read) and record whether
   caller voice turns persisted, with the history_state source named.
   This settles the section 7 fallback with evidence either way.
6. Teardown: after end and after app quit mid-call, no orphan core,
   audio, or LinkSession processes remain (process listing by pid,
   never by name pattern). Error arm: repeat start with the mic
   unavailable and capture the no-mic sentence frame.

## 14. Risks, blockers, and gaps beyond upstream issue 673

- G1 (known, issue 673): no service-socket voice op; local tracking
  swarm-erj.46. Direct private Link is the interim path, same as
  history.
- G2 (new, beyond 673): no caller-transcript event in VoiceCall
  on_event. Live caller bubbles can show activity and duration only.
  Upstream ask: a caller transcript delta and done (or final item
  text) on the same callback. Until then D2 decides whether v1 ships
  activity-only caller bubbles.
- G3 (new): LiveAudio takes no device parameters. Explicit device
  selection needs upstream parameters or a core-owned adapter; v1
  uses OS defaults and says so (D1).
- B1: sounddevice absent from this host SDK venv and from muse-core
  deps today (measured). Live audio is impossible until the extra and
  PortAudio exist for the shipped interpreter. Mock and fake tests
  are not blocked by this.
- B2: vendored closure growth. voice_call imports noise and streaming
  (vendored) and voice_gate; voice_audio imports sounddevice lazily.
  Small, but PROVENANCE and the seam gate must move in the same
  commit or the gate correctly reddens.
- B3: VM selection. CLI demands an exact vm-id; history picks the
  default VM. The driver must land on the same Muse the chat
  transport uses (D4), or calls reach the wrong Muse while looking
  successful.
- B4: replace semantics. CLI warns a call may replace another call;
  two cores (service plus app) could collide provider-side. D3
  refusal is local only; live step 1 must confirm no second-call
  hijack surprises.
- B5: transcript persistence in chat history for voice turns is
  unverified until live step 5. Restored-context claims stay
  conditional until measured.
- B6: duplex sends fail the connection if interrupted (link_client
  note). Barge-in and cancel paths need the deterministic tests in
  section 12 before any live attempt, and full-duplex stays opt-in
  (headphones).

## 15. Open decisions for the leader

- D1 devices: OS-defaults-only v1 (recommended) vs core adapter
  accepting device indexes now. Affects vendored patch surface.
- D2 caller transcript: ship activity-only caller bubbles in v1 and
  file G2 upstream (recommended), or block v1 on G2. Affects scope,
  not safety.
- D3 second start: refuse while active (recommended) vs replace (CLI
  semantics). Affects driver state machine and the refusal sentence.
- D4 VM choice: reuse the chat transport default-VM resolution
  (recommended) vs explicit per-call VM. Affects voice.py lookup.
- D5 controls: slash-first v1 (recommended) vs dedicating key chords
  now. Key allocation must pass the wizard_keys table audit either
  way.
- D6 wake word: out of scope, no vendoring (per Tom). Confirm no
  wakeword module joins the closure in the core tranche.

Implementation splits by half only after the leader lands this note
and rules on D1 to D6. Core tranche first (driver, vendoring,
extensions, tests), then TUI tranche against the landed notification
kinds (strip, bubbles, goldens), then the section 13 live check with
Tom speaking.
