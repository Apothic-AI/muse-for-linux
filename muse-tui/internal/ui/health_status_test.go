package ui

// /health and /status answer a question; the envelope is not an answer (swarm-erj.33,
// which named them as two places raw JSON reaches the screen).

import (
	"strings"
	"testing"
)

func TestSlashHealthAndStatusShowFieldsNotTheEnvelope(t *testing.T) {
	cases := []struct {
		command string
		method  string
		want    []string
	}{
		{"/health", deviceHealthMethod, []string{"hostname", "vici", "uptime", "load 1/5/15", "memory", "disk"}},
		{"/status", linkStatusMethod, []string{"transport", "mock", "paired", "registered", "detail"}},
	}
	core := mockCore(t)
	for _, tc := range cases {
		var gotMethod string
		send := func(method string, params map[string]any) (map[string]any, error) {
			gotMethod = method
			return core(method, params)
		}
		m := Model{send: send, motion: NewMotion(Tier256, false)}
		msg := m.runSlash(tc.command)()
		res, ok := msg.(extResultMsg)
		if !ok {
			t.Fatalf("%s: want extResultMsg, got %T: %#v", tc.command, msg, msg)
		}
		if gotMethod != tc.method {
			t.Fatalf("%s: method = %q, want %q", tc.command, gotMethod, tc.method)
		}
		if res.failed {
			t.Fatalf("%s: a good reply must not be marked failed: %q", tc.command, res.body)
		}
		for _, want := range tc.want {
			if !strings.Contains(res.body, want) {
				t.Errorf("%s: body does not show %q:\n%s", tc.command, want, res.body)
			}
		}
		if strings.Contains(res.body, "{") || strings.Contains(res.body, "\"payload\"") {
			t.Errorf("%s: body is still the envelope:\n%s", tc.command, res.body)
		}
	}
}

// The mono tier reaches these bodies too: /health says "C" rather than the degree
// sign, which is the same rule the Devices panel follows.
func TestSlashHealthIsASCIIAtMono(t *testing.T) {
	core := mockCore(t)
	m := Model{send: core, motion: NewMotion(TierMono, false)}
	msg := m.runSlash("/health")()
	res, ok := msg.(extResultMsg)
	if !ok {
		t.Fatalf("want extResultMsg, got %T", msg)
	}
	for _, r := range res.body {
		if r > 0x7f && r != '\n' {
			t.Fatalf("/health at mono draws %q (U+%04X):\n%s", r, r, res.body)
		}
	}
}
