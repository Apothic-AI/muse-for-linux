package ui

// The four tiers, rendered from the real view rather than from a helper: mono
// must lose colour and weight and keep every word, and the colour tiers must
// actually colour. If a view changes shape between tiers, that is a bug — the
// information has to be the same at 1 colour as at 16 million.

import (
	"strings"
	"testing"
	"time"

	"github.com/charmbracelet/lipgloss"

	"github.com/Apothic-AI/muse-tui/internal/acp"
	"github.com/Apothic-AI/muse-tui/internal/chats"
)

// tierModel is one busy chat with a finished tool chip, an open approval and a
// queued message, so the frame exercises every render path at once.
func tierModel(t *testing.T, tier Tier) Model {
	t.Helper()
	m := fixture(t, "chat-1", []chats.Entry{
		{ID: "chat-1", Title: "Fix the build", Created: at(1), Updated: at(2), Main: true},
	})
	m.tokens = NewTokens(tier, Dark)
	m.glyphs = GlyphsFor(tier)
	m.styles = stylesForTokens(m.tokens)
	m.now = fixedNow
	m.working = true
	m.turnStart = fixedNow().Add(-12 * time.Second)
	m.step = "read_file"
	m.stepIndex, m.stepTotal = 2, 3
	m = sized(t, m, 100, 24)
	m.applyToolUpdate(&acp.ToolCall{
		ID: "call-1", Title: "read_file", Kind: "read", Status: "completed",
		Locations: []string{"plan.md"},
		Content:   []acp.ToolContent{{Type: "diff", Path: "plan.md", OldText: "a", NewText: "b\nc"}},
	})
	m.permission = &permissionCard{req: approvalRequest(), deadline: fixedNow().Add(45 * time.Second)}
	m.permission.lines = len(m.permissionCardLines())
	m.messages = append(m.messages, m.permissionCardLines()...)
	m.queued = []string{"next"}
	return m
}

var allTiers = []Tier{TierMono, Tier16, Tier256, TierTruecolor}

// Every tier says the same things: the state word, the tool call, the approval
// and its countdown, the stop control and the send control.
func TestEveryTierSaysTheSameWords(t *testing.T) {
	// The open approval is the state the frame is in, so "needs you" is the
	// word for it; "working" would be the wrong line to demand here.
	words := []string{"running", "read_file", "plan.md", "needs you", "approval", "45s left", "stop (esc)"}
	for _, tier := range allTiers {
		out := plain(tierModel(t, tier).View())
		for _, w := range words {
			if !strings.Contains(out, w) {
				t.Fatalf("%v lost the word %q from its frame:\n%s", tier, w, out)
			}
		}
	}
}

// Mono emits no escape sequence at all: not a colour, not a weight, not a reset.
func TestMonoFrameCarriesNoEscapeSequences(t *testing.T) {
	out := tierModel(t, TierMono).View()
	if strings.ContainsRune(out, 0x1b) {
		t.Fatalf("mono frame contains an escape sequence:\n%q", out)
	}
}

// And the colour tiers really do resolve a colour, or the mono assertion above
// would pass for the wrong reason. This is asserted on the token layer, not on
// the rendered frame: lipgloss strips colour when stdout is not a terminal, and
// a test process is not one.
func TestColourTiersResolveAColour(t *testing.T) {
	for _, tier := range []Tier{Tier16, Tier256, TierTruecolor} {
		tk := NewTokens(tier, Dark)
		for _, role := range []Role{RoleInk, RoleAccent, RoleWarn, RoleError} {
			if _, none := tk.Colour(role).(lipgloss.NoColor); none {
				t.Fatalf("%v resolved role %v to no colour", tier, role)
			}
		}
	}
	if _, none := NewTokens(TierMono, Dark).Colour(RoleAccent).(lipgloss.NoColor); !none {
		t.Fatal("mono resolved a colour")
	}
}

// The status line's marker is the glyph table's, tier by tier, and the word is
// beside it at every one of them.
func TestStatusMarkerIsNeverTheOnlyCarrier(t *testing.T) {
	for _, tier := range allTiers {
		m := tierModel(t, tier)
		line := plain(m.statusText())
		if strings.TrimSpace(line) == "" {
			t.Fatalf("%v drew an empty status line", tier)
		}
		state, _ := m.statusState()
		if !strings.Contains(line, state.Text) {
			t.Fatalf("%v status line has no state word %q: %q", tier, state.Text, line)
		}
		if !strings.HasPrefix(line, m.glyphs.Text(state.Glyph)) {
			t.Fatalf("%v status marker = %q, want the %s glyph %q",
				tier, line, state.Name, m.glyphs.Text(state.Glyph))
		}
	}
}

// A waiting state names itself and carries a clock in every tier, which is what
// keeps the screen changing once a second without a bare spinner.
func TestWaitingLineIsNamedAndCountsDownInEveryTier(t *testing.T) {
	for _, tier := range allTiers {
		m := tierModel(t, tier)
		cur := fixedNow()
		m.now = func() time.Time { return cur }
		first := plain(m.statusText())
		cur = cur.Add(time.Second)
		second := plain(m.statusText())
		if !strings.Contains(first, "45s left") || !strings.Contains(second, "44s left") {
			t.Fatalf("%v waiting line does not count down: %q then %q", tier, first, second)
		}
		if !strings.Contains(first, "needs you") {
			t.Fatalf("%v waiting line does not name the state: %q", tier, first)
		}
	}
}
