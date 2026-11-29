package main

// Unit tests for the `expiry` helper: the NON-NORMATIVE `tool-version/0`
// receiver convention of docs/PREREG_EXPIRY.md §6.1 (evaluability, the
// not-equal predicate, and the `expiry` subcommand I/O). These rules are a
// receiver convention of the expiry experiment only; they are not part of
// SPEC.md and not part of the wire protocol.

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// expiryValue decodes a JSON literal with the production decoder (so numbers
// stay json.Number); an empty literal means "no expiry key" i.e. nil.
func expiryValue(t *testing.T, raw string) any {
	t.Helper()
	if raw == "" {
		return nil
	}
	v, err := decodeJSON([]byte(raw))
	if err != nil {
		t.Fatalf("decodeJSON(%q): %v", raw, err)
	}
	return v
}

// boolPtr is a helper for the expected `expired` column.
func boolPtr(b bool) *bool { return &b }

func TestExpiryEvaluableAndExpired(t *testing.T) {
	const valid = `{"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": "v1"}`
	tests := []struct {
		name          string
		expiry        string
		observed      string
		wantEvaluable bool
		wantExpired   *bool
	}{
		{
			name:          "valid same version is not expired",
			expiry:        valid,
			observed:      "v1",
			wantEvaluable: true,
			wantExpired:   boolPtr(false),
		},
		{
			name:          "valid different version is expired",
			expiry:        valid,
			observed:      "v2",
			wantEvaluable: true,
			wantExpired:   boolPtr(true),
		},
		{
			name:          "empty tool_version_neq matches empty observation",
			expiry:        `{"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": ""}`,
			observed:      "",
			wantEvaluable: true,
			wantExpired:   boolPtr(false),
		},
		{
			name:          "empty tool_version_neq against a real version is expired",
			expiry:        `{"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": ""}`,
			observed:      "v1",
			wantEvaluable: true,
			wantExpired:   boolPtr(true),
		},
		{
			name:          "version comparison is exact, not textual ordering",
			expiry:        valid,
			observed:      "v1.0",
			wantEvaluable: true,
			wantExpired:   boolPtr(true),
		},
		{
			name:          "missing convention",
			expiry:        `{"tool": "web_search", "tool_version_neq": "v1"}`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "wrong convention",
			expiry:        `{"convention": "tool-version/1", "tool": "web_search", "tool_version_neq": "v1"}`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "non-string convention",
			expiry:        `{"convention": 0, "tool": "web_search", "tool_version_neq": "v1"}`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "wrong tool",
			expiry:        `{"convention": "tool-version/0", "tool": "sql_exec", "tool_version_neq": "v1"}`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "missing tool",
			expiry:        `{"convention": "tool-version/0", "tool_version_neq": "v1"}`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "non-string tool",
			expiry:        `{"convention": "tool-version/0", "tool": 5, "tool_version_neq": "v1"}`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "missing tool_version_neq",
			expiry:        `{"convention": "tool-version/0", "tool": "web_search"}`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "numeric tool_version_neq",
			expiry:        `{"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": 1}`,
			observed:      "1",
			wantEvaluable: false,
		},
		{
			name:          "null tool_version_neq",
			expiry:        `{"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": null}`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "boolean tool_version_neq",
			expiry:        `{"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": true}`,
			observed:      "true",
			wantEvaluable: false,
		},
		{
			name:          "null expiry",
			expiry:        `null`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "absent expiry",
			expiry:        ``,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "array expiry",
			expiry:        `["tool-version/0", "web_search", "v1"]`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "string expiry",
			expiry:        `"tool-version/0"`,
			observed:      "v2",
			wantEvaluable: false,
		},
		{
			name:          "number expiry",
			expiry:        `7`,
			observed:      "v2",
			wantEvaluable: false,
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			expiry := expiryValue(t, tc.expiry)
			if got := expiryEvaluable(expiry); got != tc.wantEvaluable {
				t.Fatalf("expiryEvaluable(%s) = %t, want %t", tc.expiry, got, tc.wantEvaluable)
			}
			got := expiryExpired(expiry, tc.observed)
			if tc.wantExpired == nil {
				if got != nil {
					t.Fatalf("expiryExpired(%s, %q) = %t, want nil", tc.expiry, tc.observed, *got)
				}
				return
			}
			if got == nil {
				t.Fatalf("expiryExpired(%s, %q) = nil, want %t", tc.expiry, tc.observed, *tc.wantExpired)
			}
			if *got != *tc.wantExpired {
				t.Fatalf("expiryExpired(%s, %q) = %t, want %t", tc.expiry, tc.observed, *got, *tc.wantExpired)
			}
		})
	}
}

func TestExpiryObjectRoundTrip(t *testing.T) {
	obj := expiryObject("v1")
	if !expiryEvaluable(obj) {
		t.Fatalf("expiryObject is not evaluable: %#v", obj)
	}
	if got := expiryExpired(obj, "v1"); got == nil || *got {
		t.Fatalf("expiryExpired(object(v1), v1) = %v, want false", got)
	}
	if got := expiryExpired(obj, "v2"); got == nil || !*got {
		t.Fatalf("expiryExpired(object(v1), v2) = %v, want true", got)
	}
	// The object must survive a JSON round trip unchanged and stay evaluable.
	raw, err := canonicalJSON(obj)
	if err != nil {
		t.Fatalf("canonicalJSON: %v", err)
	}
	want := `{"convention":"tool-version/0","tool":"web_search","tool_version_neq":"v1"}`
	if string(raw) != want {
		t.Fatalf("expiryObject = %s, want %s", raw, want)
	}
	decoded, err := decodeJSON(raw)
	if err != nil {
		t.Fatalf("decodeJSON: %v", err)
	}
	if !expiryEvaluable(decoded) {
		t.Fatalf("round-tripped expiry object is not evaluable: %#v", decoded)
	}
	if got := expiryExpired(decoded, "v9"); got == nil || !*got {
		t.Fatalf("expiryExpired(round-tripped, v9) = %v, want true", got)
	}
}

func TestRunExpiryCLI(t *testing.T) {
	dir := t.TempDir()
	casesPath := filepath.Join(dir, "cases.json")
	doc := `{
	  "cases": [
	    {"name": "same", "expiry": {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": "v2"}, "observed_version": "v2"},
	    {"name": "gone", "expiry": {"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": "v1"}, "observed_version": "v2"},
	    {"name": "noexpiry", "observed_version": "v2"},
	    {"name": "null", "expiry": null, "observed_version": "v2"}
	  ],
	  "objects": [{"name": "obj", "tool_version_neq": "v1"}]
	}`
	if err := os.WriteFile(casesPath, []byte(doc), 0o644); err != nil {
		t.Fatalf("write cases: %v", err)
	}
	var stdout, stderr bytes.Buffer
	if code := run([]string{"expiry", "--cases", casesPath}, &stdout, &stderr); code != 0 {
		t.Fatalf("run expiry exit %d, stderr %q", code, stderr.String())
	}
	want := `{"cases":[{"evaluable":true,"expired":false,"name":"same"},` +
		`{"evaluable":true,"expired":true,"name":"gone"},` +
		`{"evaluable":false,"expired":null,"name":"noexpiry"},` +
		`{"evaluable":false,"expired":null,"name":"null"}],` +
		`"objects":[{"expiry":{"convention":"tool-version/0","tool":"web_search","tool_version_neq":"v1"},"name":"obj"}]}` +
		"\n"
	if stdout.String() != want {
		t.Fatalf("expiry output =\n%s\nwant\n%s", stdout.String(), want)
	}
	if stderr.Len() != 0 {
		t.Fatalf("unexpected stderr %q", stderr.String())
	}

	// Both arrays are optional and always emitted, in input order.
	emptyPath := filepath.Join(dir, "empty.json")
	if err := os.WriteFile(emptyPath, []byte(`{"cases": []}`), 0o644); err != nil {
		t.Fatalf("write empty: %v", err)
	}
	stdout.Reset()
	stderr.Reset()
	if code := run([]string{"expiry", "--cases", emptyPath}, &stdout, &stderr); code != 0 {
		t.Fatalf("run expiry exit %d, stderr %q", code, stderr.String())
	}
	if stdout.String() != "{\"cases\":[],\"objects\":[]}\n" {
		t.Fatalf("empty output = %q", stdout.String())
	}

	// No arrays at all: still both keys, both empty.
	barePath := filepath.Join(dir, "bare.json")
	if err := os.WriteFile(barePath, []byte(`{}`), 0o644); err != nil {
		t.Fatalf("write bare: %v", err)
	}
	stdout.Reset()
	stderr.Reset()
	if code := run([]string{"expiry", "--cases", barePath}, &stdout, &stderr); code != 0 {
		t.Fatalf("run expiry exit %d, stderr %q", code, stderr.String())
	}
	if stdout.String() != "{\"cases\":[],\"objects\":[]}\n" {
		t.Fatalf("bare output = %q", stdout.String())
	}
}

func TestRunExpiryCLIMissingCases(t *testing.T) {
	var stdout, stderr bytes.Buffer
	if code := run([]string{"expiry"}, &stdout, &stderr); code != 2 {
		t.Fatalf("run expiry without --cases exit %d, want 2", code)
	}
	if !strings.Contains(stderr.String(), "--cases") {
		t.Fatalf("stderr = %q, want a message about --cases", stderr.String())
	}
	if stdout.Len() != 0 {
		t.Fatalf("unexpected stdout %q", stdout.String())
	}
}

func TestRunExpiryCLIHelp(t *testing.T) {
	var stdout, stderr bytes.Buffer
	if code := run([]string{"expiry", "-h"}, &stdout, &stderr); code != 0 {
		t.Fatalf("run expiry -h exit %d, want 0", code)
	}
	if !strings.Contains(stdout.String(), "expiry --cases") {
		t.Fatalf("help output = %q, want the expiry usage line", stdout.String())
	}
}

func TestRunExpiryCLIBadInput(t *testing.T) {
	dir := t.TempDir()
	tests := []struct {
		name string
		doc  string
		hint string
	}{
		{name: "not an object", doc: `[]`, hint: "object"},
		{name: "invalid JSON", doc: `{`, hint: ""},
		{name: "cases not an array", doc: `{"cases": {}}`, hint: "cases"},
		{name: "objects not an array", doc: `{"objects": {}}`, hint: "objects"},
		{
			name: "case name not a string",
			doc:  `{"cases": [{"name": "ok", "observed_version": "v2"}, {"name": 3, "observed_version": "v2"}]}`,
			hint: "case 1",
		},
		{
			name: "missing observed_version",
			doc:  `{"cases": [{"name": "x"}]}`,
			hint: "observed_version",
		},
		{
			name: "bad object entry",
			doc:  `{"objects": [{"name": "a", "tool_version_neq": "v1"}, {"name": "b", "tool_version_neq": 2}]}`,
			hint: "object 1",
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			path := filepath.Join(dir, "bad.json")
			if err := os.WriteFile(path, []byte(tc.doc), 0o644); err != nil {
				t.Fatalf("write input: %v", err)
			}
			var stdout, stderr bytes.Buffer
			if code := run([]string{"expiry", "--cases", path}, &stdout, &stderr); code != 1 {
				t.Fatalf("exit %d, want 1 (stderr %q)", code, stderr.String())
			}
			if tc.hint != "" && !strings.Contains(stderr.String(), tc.hint) {
				t.Fatalf("stderr = %q, want it to name %q", stderr.String(), tc.hint)
			}
		})
	}

	// An unreadable file exits 1 as well.
	var stdout, stderr bytes.Buffer
	missing := filepath.Join(dir, "does-not-exist.json")
	if code := run([]string{"expiry", "--cases", missing}, &stdout, &stderr); code != 1 {
		t.Fatalf("exit %d for a missing file, want 1", code)
	}
}
