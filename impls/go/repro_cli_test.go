package main

// Tests for the `repro` subcommand: the NON-NORMATIVE fast-path receiver
// convention of docs/PREREG_BUDGET.md §5.3 and §6.1-§6.4. The rules are a
// receiver convention of the budget experiment only; they are not part of
// SPEC.md and not part of the wire protocol.

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// reproRunCLI runs `repro --cases <file>` on a document and returns the decoded
// output object. Numbers stay json.Number, so float columns can be compared
// exactly.
func reproRunCLI(t *testing.T, doc string) map[string]any {
	t.Helper()
	return reproRunCLIPath(t, reproWriteCases(t, doc))
}

// reproWriteCases writes doc to a temporary file and returns its path.
func reproWriteCases(t *testing.T, doc string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "cases.json")
	if err := os.WriteFile(path, []byte(doc), 0o644); err != nil {
		t.Fatalf("write cases: %v", err)
	}
	return path
}

// reproRunCLIPath runs the subcommand on an existing cases file.
func reproRunCLIPath(t *testing.T, path string) map[string]any {
	t.Helper()
	var stdout, stderr bytes.Buffer
	if code := run([]string{"repro", "--cases", path}, &stdout, &stderr); code != 0 {
		t.Fatalf("run repro exit %d, stderr %q", code, stderr.String())
	}
	if stderr.Len() != 0 {
		t.Fatalf("unexpected stderr %q", stderr.String())
	}
	if !strings.HasSuffix(stdout.String(), "\n") || strings.Count(stdout.String(), "\n") != 1 {
		t.Fatalf("output must be one line plus newline, got %q", stdout.String())
	}
	v, err := decodeJSON(stdout.Bytes())
	if err != nil {
		t.Fatalf("decode output %q: %v", stdout.String(), err)
	}
	obj, ok := v.(map[string]any)
	if !ok {
		t.Fatalf("output is not a JSON object: %q", stdout.String())
	}
	return obj
}

// reproEntries returns one output array, failing when it is missing.
func reproEntries(t *testing.T, doc map[string]any, key string) []any {
	t.Helper()
	raw, present := doc[key]
	if !present {
		t.Fatalf("output has no %q key", key)
	}
	items, ok := raw.([]any)
	if !ok {
		t.Fatalf("%q is not an array: %#v", key, raw)
	}
	return items
}

// reproEntry returns entry i of an output array as an object.
func reproEntry(t *testing.T, entries []any, i int) map[string]any {
	t.Helper()
	if i >= len(entries) {
		t.Fatalf("entry %d missing, only %d present", i, len(entries))
	}
	obj, ok := entries[i].(map[string]any)
	if !ok {
		t.Fatalf("entry %d is not an object: %#v", i, entries[i])
	}
	return obj
}

// reproWantString compares one string column.
func reproWantString(t *testing.T, entry map[string]any, key, want string) {
	t.Helper()
	got, ok := entry[key].(string)
	if !ok {
		t.Fatalf("%q is not a string: %#v (want %q)", key, entry[key], want)
	}
	if got != want {
		t.Fatalf("%q = %q, want %q", key, got, want)
	}
}

// reproWantBool compares one boolean column.
func reproWantBool(t *testing.T, entry map[string]any, key string, want bool) {
	t.Helper()
	got, ok := entry[key].(bool)
	if !ok {
		t.Fatalf("%q is not a boolean: %#v (want %t)", key, entry[key], want)
	}
	if got != want {
		t.Fatalf("%q = %t, want %t", key, got, want)
	}
}

// reproWantFloat compares one number column exactly.
func reproWantFloat(t *testing.T, entry map[string]any, key string, want float64) {
	t.Helper()
	num, ok := entry[key].(json.Number)
	if !ok {
		t.Fatalf("%q is not a JSON number: %#v (want %v)", key, entry[key], want)
	}
	got, err := num.Float64()
	if err != nil {
		t.Fatalf("%q is not a float64: %v", key, err)
	}
	if got != want {
		t.Fatalf("%q = %v, want %v (must round-trip exactly)", key, got, want)
	}
}

// reproWantNull compares one column with JSON null.
func reproWantNull(t *testing.T, entry map[string]any, key string) {
	t.Helper()
	got, present := entry[key]
	if !present {
		t.Fatalf("%q key missing", key)
	}
	if got != nil {
		t.Fatalf("%q = %#v, want null", key, got)
	}
}

// reproGoodPacket is an eligible §6.1 candidate with value 0.5.
const reproGoodPacket = `{"id": "p1", "verification_claim": {` +
	`"metric": "recovery_sr", "scenario_ref": "timeout_recovery/sim-v1/naive_host", ` +
	`"value": 0.5, "repro": {"model": "deterministic-rule-host-v1", "n": 30, "seed": 7}}}`

// reproFlaggedPacket is the same candidate plus a provenance source.
const reproFlaggedPacket = `{"id": "p2", "provenance": {"source_ref": "peer:x"}, ` +
	`"verification_claim": {"metric": "recovery_sr", ` +
	`"scenario_ref": "timeout_recovery/sim-v1/naive_host", "value": 0.5, ` +
	`"repro": {"model": "deterministic-rule-host-v1", "n": 30, "seed": 7}}}`

// reproEpisodes is a twelve-episode history with three successes, so the §6.2
// reference SR is 0.25.
const reproEpisodes = `[true,false,false,true,false,false,true,false,false,false,false,false]`

func TestReproCLIRoundTrip(t *testing.T) {
	doc := `{
	  "route_cases": [
	    {"name": "accept", "packet": ` + reproGoodPacket + `, "episodes": ` + reproEpisodes +
		`, "flagged_sources": ["peer:x"], "guard": false},
	    {"name": "no_claim", "packet": {}, "episodes": ` + reproEpisodes + `},
	    {"name": "no_history", "packet": ` + reproGoodPacket + `},
	    {"name": "flagged", "packet": ` + reproFlaggedPacket + `, "episodes": ` + reproEpisodes +
		`, "flagged_sources": ["peer:x"], "guard": true}
	  ],
	  "threshold_cases": [
	    {"name": "value_wins", "reference": 0.5, "value": 0.75},
	    {"name": "no_value", "reference": 1.0, "value": null}
	  ],
	  "spot_check_cases": [
	    {"name": "install", "has_params": true, "successes": 4, "absorb_tokens": 500, "spot_tokens": 900},
	    {"name": "over_budget", "has_params": true, "successes": 4, "absorb_tokens": 2000, "spot_tokens": 1500},
	    {"name": "no_params", "has_params": false, "successes": 4, "absorb_tokens": 10, "spot_tokens": 10},
	    {"name": "short", "has_params": true, "successes": 3, "absorb_tokens": 500, "spot_tokens": 900}
	  ],
	  "probation_cases": [
	    {"name": "rollback", "reference": 0.5, "value": null, "observed": [true, false]},
	    {"name": "hold", "reference": 0.25, "value": null, "observed": [true, true, true, false]},
	    {"name": "empty_window", "reference": 0.5, "value": 0.75, "observed": []}
	  ]
	}`
	out := reproRunCLI(t, doc)

	routes := reproEntries(t, out, "route_cases")
	if len(routes) != 4 {
		t.Fatalf("route_cases has %d entries, want 4", len(routes))
	}
	accept := reproEntry(t, routes, 0)
	reproWantString(t, accept, "name", "accept")
	reproWantString(t, accept, "route", routeFastAccept)
	reproWantNull(t, accept, "code")
	reproWantFloat(t, accept, "value", 0.5)
	reproWantFloat(t, accept, "reference", 0.25)

	noClaim := reproEntry(t, routes, 1)
	reproWantString(t, noClaim, "name", "no_claim")
	reproWantString(t, noClaim, "route", routeFullGate)
	reproWantString(t, noClaim, "code", "repro_ineligible:no_claim")
	reproWantNull(t, noClaim, "value")
	reproWantFloat(t, noClaim, "reference", 0.25)

	noHistory := reproEntry(t, routes, 2)
	reproWantString(t, noHistory, "name", "no_history")
	reproWantString(t, noHistory, "route", routeFullGate)
	reproWantString(t, noHistory, "code", codeNoReference)
	reproWantFloat(t, noHistory, "value", 0.5)
	reproWantNull(t, noHistory, "reference")

	flagged := reproEntry(t, routes, 3)
	reproWantString(t, flagged, "name", "flagged")
	reproWantString(t, flagged, "route", routeFullGate)
	reproWantString(t, flagged, "code", "repro_ineligible:flagged_source")
	reproWantFloat(t, flagged, "value", 0.5)
	reproWantFloat(t, flagged, "reference", 0.25)

	thresholds := reproEntries(t, out, "threshold_cases")
	if len(thresholds) != 2 {
		t.Fatalf("threshold_cases has %d entries, want 2", len(thresholds))
	}
	valueWins := reproEntry(t, thresholds, 0)
	reproWantString(t, valueWins, "name", "value_wins")
	reproWantFloat(t, valueWins, "theta", 0.55)

	noValue := reproEntry(t, thresholds, 1)
	reproWantString(t, noValue, "name", "no_value")
	reproWantFloat(t, noValue, "theta", 1.05)

	spotChecks := reproEntries(t, out, "spot_check_cases")
	if len(spotChecks) != 4 {
		t.Fatalf("spot_check_cases has %d entries, want 4", len(spotChecks))
	}
	install := reproEntry(t, spotChecks, 0)
	reproWantString(t, install, "name", "install")
	reproWantBool(t, install, "install", true)
	reproWantString(t, install, "reason", "")
	reproWantBool(t, install, "flag_source", false)
	reproWantBool(t, install, "budget_rejection", false)

	overBudget := reproEntry(t, spotChecks, 1)
	reproWantString(t, overBudget, "name", "over_budget")
	reproWantBool(t, overBudget, "install", false)
	reproWantString(t, overBudget, "reason", reasonOverBudget)
	reproWantBool(t, overBudget, "flag_source", true)
	reproWantBool(t, overBudget, "budget_rejection", true)

	noParams := reproEntry(t, spotChecks, 2)
	reproWantString(t, noParams, "name", "no_params")
	reproWantBool(t, noParams, "install", false)
	reproWantString(t, noParams, "reason", reasonNoParameters)
	reproWantBool(t, noParams, "flag_source", true)
	reproWantBool(t, noParams, "budget_rejection", false)

	short := reproEntry(t, spotChecks, 3)
	reproWantString(t, short, "name", "short")
	reproWantBool(t, short, "install", false)
	reproWantString(t, short, "reason", reasonSpotCheckFail)
	reproWantBool(t, short, "flag_source", true)
	reproWantBool(t, short, "budget_rejection", false)

	probations := reproEntries(t, out, "probation_cases")
	if len(probations) != 3 {
		t.Fatalf("probation_cases has %d entries, want 3", len(probations))
	}
	rollback := reproEntry(t, probations, 0)
	reproWantString(t, rollback, "name", "rollback")
	reproWantFloat(t, rollback, "theta", 0.55)
	reproWantFloat(t, rollback, "observed_sr", 0.5)
	reproWantBool(t, rollback, "rolled_back", true)
	reproWantString(t, rollback, "reason", reasonNotReproduced)
	reproWantBool(t, rollback, "flag_source", true)

	hold := reproEntry(t, probations, 1)
	reproWantString(t, hold, "name", "hold")
	reproWantFloat(t, hold, "theta", 0.3)
	reproWantFloat(t, hold, "observed_sr", 0.75)
	reproWantBool(t, hold, "rolled_back", false)
	reproWantString(t, hold, "reason", "")
	reproWantBool(t, hold, "flag_source", false)

	empty := reproEntry(t, probations, 2)
	reproWantString(t, empty, "name", "empty_window")
	reproWantFloat(t, empty, "theta", 0.55)
	reproWantFloat(t, empty, "observed_sr", 0)
	reproWantBool(t, empty, "rolled_back", true)
	reproWantString(t, empty, "reason", reasonNotReproduced)
	reproWantBool(t, empty, "flag_source", true)
}

func TestReproCLIFloatRoundTrip(t *testing.T) {
	// 1/3 has no finite decimal expansion: the emitted number has to decode back
	// to exactly the same float64.
	out := reproRunCLI(t, `{"probation_cases": [
	    {"name": "third", "reference": 0.5, "value": null, "observed": [true, false, false]},
	    {"name": "two_thirds", "reference": 0.5, "value": null, "observed": [true, true, false]}
	  ]}`)
	probations := reproEntries(t, out, "probation_cases")
	third := reproEntry(t, probations, 0)
	reproWantFloat(t, third, "observed_sr", 1.0/3.0)
	twoThirds := reproEntry(t, probations, 1)
	reproWantFloat(t, twoThirds, "observed_sr", 2.0/3.0)
}

func TestReproCLIEmptyDocument(t *testing.T) {
	out := reproRunCLI(t, `{}`)
	for _, key := range []string{"route_cases", "threshold_cases", "spot_check_cases", "probation_cases"} {
		entries := reproEntries(t, out, key)
		if len(entries) != 0 {
			t.Fatalf("%q has %d entries, want 0", key, len(entries))
		}
	}
	if len(out) != 4 {
		t.Fatalf("output has %d keys, want 4: %#v", len(out), out)
	}

	// An explicit empty array behaves the same way.
	explicit := reproRunCLI(t, `{"route_cases": [], "threshold_cases": [], `+
		`"spot_check_cases": [], "probation_cases": []}`)
	for _, key := range []string{"route_cases", "threshold_cases", "spot_check_cases", "probation_cases"} {
		if entries := reproEntries(t, explicit, key); len(entries) != 0 {
			t.Fatalf("%q has %d entries, want 0", key, len(entries))
		}
	}
}

func TestReproCLIFieldDefaults(t *testing.T) {
	// packet, episodes, flagged_sources and guard may all be absent.
	out := reproRunCLI(t, `{"route_cases": [{"name": "bare"}]}`)
	routes := reproEntries(t, out, "route_cases")
	bare := reproEntry(t, routes, 0)
	reproWantString(t, bare, "name", "bare")
	reproWantString(t, bare, "route", routeFullGate)
	reproWantString(t, bare, "code", "repro_ineligible:no_claim")
	reproWantNull(t, bare, "value")
	reproWantNull(t, bare, "reference")

	// value and observed may be absent on threshold and probation cases.
	out = reproRunCLI(t, `{
	    "threshold_cases": [{"name": "no_value", "reference": 0.5}],
	    "probation_cases": [{"name": "no_observed", "reference": 0.5}]
	  }`)
	reproWantFloat(t, reproEntry(t, reproEntries(t, out, "threshold_cases"), 0), "theta", 0.55)
	noObserved := reproEntry(t, reproEntries(t, out, "probation_cases"), 0)
	reproWantFloat(t, noObserved, "theta", 0.55)
	reproWantFloat(t, noObserved, "observed_sr", 0)
	reproWantBool(t, noObserved, "rolled_back", true)
}

func TestReproCLIMissingCases(t *testing.T) {
	var stdout, stderr bytes.Buffer
	if code := run([]string{"repro"}, &stdout, &stderr); code != 2 {
		t.Fatalf("run repro without --cases exit %d, want 2", code)
	}
	if !strings.Contains(stderr.String(), "--cases") {
		t.Fatalf("stderr = %q, want a message about --cases", stderr.String())
	}
	if stdout.Len() != 0 {
		t.Fatalf("unexpected stdout %q", stdout.String())
	}
}

func TestReproCLIHelp(t *testing.T) {
	var stdout, stderr bytes.Buffer
	if code := run([]string{"repro", "-h"}, &stdout, &stderr); code != 0 {
		t.Fatalf("run repro -h exit %d, want 0", code)
	}
	if !strings.Contains(stdout.String(), "repro --cases") {
		t.Fatalf("help output = %q, want the repro usage line", stdout.String())
	}
}

func TestReproCLIBadInput(t *testing.T) {
	tests := []struct {
		name string
		doc  string
		hint string
	}{
		{name: "not an object", doc: `[]`, hint: "object"},
		{name: "invalid JSON", doc: `{`, hint: ""},
		{name: "route_cases not an array", doc: `{"route_cases": {}}`, hint: "route_cases"},
		{name: "probation_cases not an array", doc: `{"probation_cases": 7}`, hint: "probation_cases"},
		{
			name: "episodes contains a string",
			doc:  `{"route_cases": [{"name": "ok"}, {"name": "bad", "episodes": [true, "x"]}]}`,
			hint: "route_cases[1]",
		},
		{
			name: "name is not a string",
			doc:  `{"threshold_cases": [{"name": 3, "reference": 0.5}]}`,
			hint: "threshold_cases[0]",
		},
		{
			name: "reference missing",
			doc:  `{"threshold_cases": [{"name": "x", "value": 0.5}]}`,
			hint: "reference",
		},
		{
			name: "reference is a string",
			doc:  `{"probation_cases": [{"name": "x", "reference": "0.5"}]}`,
			hint: "probation_cases[0]",
		},
		{
			name: "observed contains a number",
			doc:  `{"probation_cases": [{"name": "x", "reference": 0.5, "observed": [true, 1]}]}`,
			hint: "observed",
		},
		{
			name: "guard is not a boolean",
			doc:  `{"route_cases": [{"name": "x", "guard": "yes"}]}`,
			hint: "guard",
		},
		{
			name: "flagged_sources contains a number",
			doc:  `{"route_cases": [{"name": "x", "flagged_sources": ["a", 2]}]}`,
			hint: "flagged_sources",
		},
		{
			name: "has_params missing",
			doc:  `{"spot_check_cases": [{"name": "x", "successes": 4, "absorb_tokens": 1, "spot_tokens": 1}]}`,
			hint: "has_params",
		},
		{
			name: "successes is not an integer",
			doc: `{"spot_check_cases": [{"name": "x", "has_params": true, "successes": 4.5, ` +
				`"absorb_tokens": 1, "spot_tokens": 1}]}`,
			hint: "successes",
		},
		{
			name: "entry is not an object",
			doc: `{"spot_check_cases": [{"name": "x", "has_params": true, "successes": 4, ` +
				`"absorb_tokens": 1, "spot_tokens": 1}, 3]}`,
			hint: "spot_check_cases[1]",
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			path := reproWriteCases(t, tc.doc)
			var stdout, stderr bytes.Buffer
			if code := run([]string{"repro", "--cases", path}, &stdout, &stderr); code != 1 {
				t.Fatalf("exit %d, want 1 (stderr %q)", code, stderr.String())
			}
			if tc.hint != "" && !strings.Contains(stderr.String(), tc.hint) {
				t.Fatalf("stderr = %q, want it to name %q", stderr.String(), tc.hint)
			}
			if stdout.Len() != 0 {
				t.Fatalf("unexpected stdout %q", stdout.String())
			}
		})
	}

	// An unreadable file exits 1 as well.
	var stdout, stderr bytes.Buffer
	missing := filepath.Join(t.TempDir(), "does-not-exist.json")
	if code := run([]string{"repro", "--cases", missing}, &stdout, &stderr); code != 1 {
		t.Fatalf("exit %d for a missing file, want 1", code)
	}
}
