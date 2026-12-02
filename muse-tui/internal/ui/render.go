package ui

// The model's small render helpers. They are methods because the separator, the
// ellipsis and the paint all come from the model's own tokens and glyphs: two
// models at two tiers may draw the same line differently and must never consult
// a process global to decide.

// sep is the tier's separator between the parts of a line.
func (m Model) sep() string { return m.glyphsFor().Text(GlyphSep) }

// ell is the tier's truncation mark.
func (m Model) ell() string { return m.glyphsFor().Text(GlyphEllipsis) }

// inputHint is the composer's placeholder while nothing is pending. The ellipsis
// is the tier's, not a pasted "…": a mono placeholder must be ASCII like every
// other byte in a mono frame.
func (m Model) inputHint() string {
	return "Message Muse" + m.ell() + "  ( /help for commands )"
}

// workingHint is the same placeholder while a turn runs.
func (m Model) workingHint() string {
	return "Message Muse" + m.ell() + "  ( queued while it works )"
}

// dim is the quiet paint used for secondary text.
func (m Model) dim(s string) string { return m.styles.muted.Render(s) }

// userSay is a line the person typed, with its author named.
func (m Model) userSay(text string) string { return m.styles.user.Render("you") + "  " + text }

// museSay is a line the agent said, with its author named.
func (m Model) museSay(text string) string { return m.styles.assistant.Render("Muse") + "  " + text }
