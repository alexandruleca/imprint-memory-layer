package instructions

import (
	"strings"
	"testing"
)

// Every rules block, full and short, makes Imprint's Artifacts the first
// pick for work made to be looked at and names the skill (ADR 0411).
func TestEveryRulesBlockCarriesTheArtifactRule(t *testing.T) {
	for client := range rules {
		for _, full := range []bool{true, false} {
			block := Rule(client, full)
			for _, want := range []string{ArtifactRule, "`imprint-artifacts`"} {
				if !strings.Contains(block, want) {
					t.Errorf("%s (full=%v) lacks %q", client, full, want)
				}
			}
		}
	}
}
