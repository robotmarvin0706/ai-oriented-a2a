package main

// `expiry` subcommand: the non-normative `tool-version/0` receiver convention
// of docs/PREREG_EXPIRY.md §6.1.
//
// This helper is NON-NORMATIVE. The rules implemented here are a receiver
// convention used by the expiry experiment only; they are not part of SPEC.md
// and not part of the wire protocol. schema/experience-packet.schema.json
// declares `expiry` as an open object, and no receiver is required to read it.
//
// §6.1 convention, inside the packet's `expiry` object:
//
//	{"convention": "tool-version/0", "tool": "web_search", "tool_version_neq": "v1"}
//
// Semantics: the packet is expired for a receiver when the version string the
// receiver currently observes for `tool` is not equal to `tool_version_neq`.
// If `convention` is missing or different, `tool` names a tool the receiver
// does not use, or `tool_version_neq` is missing or not a string, the predicate
// is not evaluable: it never fires.
//
// CLI:
//
//	<binary> expiry --cases <file.json>
//
// Input (decoded with decodeJSON, so numbers stay json.Number):
//
//	{"cases":   [{"name": "...", "expiry": <any JSON or key absent>, "observed_version": "v2"}],
//	 "objects": [{"name": "...", "tool_version_neq": "v1"}]}
//
// Both arrays are optional (missing = empty). A case without an `expiry` key is
// treated as nil.
//
// Output on stdout, one line of key-sorted JSON:
//
//	{"cases": [{"name": "...", "evaluable": true, "expired": false}],
//	 "objects": [{"name": "...", "expiry": {...}}]}
//
// `expired` is JSON null when the predicate is not evaluable. Result order
// follows input order and both arrays are always emitted (empty, not null).

import (
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
)

// expiryConvention is the only convention string this receiver understands
// (§6.1).
const expiryConvention = "tool-version/0"

// expiryTool is the only tool this receiver knows the version of (§6.1).
const expiryTool = "web_search"

// expiryObject builds the `expiry` object of §6.1 for one version string.
func expiryObject(toolVersionNeq string) map[string]any {
	return map[string]any{
		"convention":       expiryConvention,
		"tool":             expiryTool,
		"tool_version_neq": toolVersionNeq,
	}
}

// expiryEvaluable reports whether the §6.1 predicate can be evaluated at all.
// It is true only for an object whose `convention` is exactly "tool-version/0",
// whose `tool` is exactly "web_search", and whose `tool_version_neq` is a
// string (the empty string counts). Every other shape is not evaluable.
func expiryEvaluable(expiry any) bool {
	obj, ok := expiry.(map[string]any)
	if !ok {
		return false
	}
	convention, ok := obj["convention"].(string)
	if !ok || convention != expiryConvention {
		return false
	}
	tool, ok := obj["tool"].(string)
	if !ok || tool != expiryTool {
		return false
	}
	if _, ok := obj["tool_version_neq"].(string); !ok {
		return false
	}
	return true
}

// expiryExpired applies the §6.1 predicate. It returns nil when the object is
// not evaluable (the predicate never fires), otherwise a pointer to
// observedVersion != tool_version_neq.
func expiryExpired(expiry any, observedVersion string) *bool {
	if !expiryEvaluable(expiry) {
		return nil
	}
	expected := expiry.(map[string]any)["tool_version_neq"].(string)
	expired := observedVersion != expected
	return &expired
}

// expiryOptions is the parsed `expiry` configuration.
type expiryOptions struct {
	CasesPath string
}

// expiryCase is one input case of the cases array.
type expiryCase struct {
	Name            string
	Expiry          any
	ObservedVersion string
}

// expiryNamedObject is one entry of the objects array.
type expiryNamedObject struct {
	Name           string
	ToolVersionNeq string
}

// runExpiry implements the `expiry` subcommand; it returns the process exit
// code. Bad flags exit 2, an unusable file exits 1.
func runExpiry(args []string, stdout, stderr io.Writer) int {
	opts, err := parseExpiryArgs(args)
	if err != nil {
		if errors.Is(err, flag.ErrHelp) {
			fmt.Fprint(stdout, usage)
			return 0
		}
		fmt.Fprintf(stderr, "a2a-go expiry: %v\n", err)
		return 2
	}
	out, err := expiryReport(opts)
	if err != nil {
		fmt.Fprintf(stderr, "a2a-go expiry: %v\n", err)
		return 1
	}
	if _, err := fmt.Fprintf(stdout, "%s\n", out); err != nil {
		fmt.Fprintf(stderr, "a2a-go expiry: %v\n", err)
		return 1
	}
	return 0
}

// parseExpiryArgs parses the `expiry` flags.
func parseExpiryArgs(args []string) (*expiryOptions, error) {
	fs := flag.NewFlagSet("expiry", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	casesPath := fs.String("cases", "", "path to the expiry cases JSON file (required)")
	if err := fs.Parse(args); err != nil {
		return nil, err
	}
	if fs.NArg() > 0 {
		return nil, fmt.Errorf("unexpected argument %q", fs.Arg(0))
	}
	if *casesPath == "" {
		return nil, errors.New("--cases is required")
	}
	return &expiryOptions{CasesPath: *casesPath}, nil
}

// expiryReport loads the cases file and returns the JSON document for stdout.
func expiryReport(opts *expiryOptions) ([]byte, error) {
	raw, err := os.ReadFile(opts.CasesPath)
	if err != nil {
		return nil, fmt.Errorf("read cases: %w", err)
	}
	cases, objects, err := parseExpiryFile(raw)
	if err != nil {
		return nil, fmt.Errorf("cases %s: %w", opts.CasesPath, err)
	}
	caseResults := make([]any, 0, len(cases))
	for _, c := range cases {
		entry := map[string]any{
			"name":      c.Name,
			"evaluable": expiryEvaluable(c.Expiry),
		}
		if expired := expiryExpired(c.Expiry, c.ObservedVersion); expired != nil {
			entry["expired"] = *expired
		} else {
			entry["expired"] = nil
		}
		caseResults = append(caseResults, entry)
	}
	objectResults := make([]any, 0, len(objects))
	for _, o := range objects {
		objectResults = append(objectResults, map[string]any{
			"name":   o.Name,
			"expiry": expiryObject(o.ToolVersionNeq),
		})
	}
	return canonicalJSON(map[string]any{"cases": caseResults, "objects": objectResults})
}

// parseExpiryFile decodes the cases document. Both arrays are optional.
func parseExpiryFile(raw []byte) ([]expiryCase, []expiryNamedObject, error) {
	v, err := decodeJSON(raw)
	if err != nil {
		return nil, nil, err
	}
	doc, ok := v.(map[string]any)
	if !ok {
		return nil, nil, errors.New("expected a JSON object with \"cases\" and \"objects\"")
	}
	var cases []expiryCase
	if rawCases, present := doc["cases"]; present {
		items, ok := rawCases.([]any)
		if !ok {
			return nil, nil, errors.New("\"cases\" must be an array")
		}
		cases = make([]expiryCase, 0, len(items))
		for i, item := range items {
			c, err := parseExpiryCase(item)
			if err != nil {
				return nil, nil, fmt.Errorf("case %d: %w", i, err)
			}
			cases = append(cases, c)
		}
	}
	var objects []expiryNamedObject
	if rawObjects, present := doc["objects"]; present {
		items, ok := rawObjects.([]any)
		if !ok {
			return nil, nil, errors.New("\"objects\" must be an array")
		}
		objects = make([]expiryNamedObject, 0, len(items))
		for i, item := range items {
			o, err := parseExpiryNamedObject(item)
			if err != nil {
				return nil, nil, fmt.Errorf("object %d: %w", i, err)
			}
			objects = append(objects, o)
		}
	}
	return cases, objects, nil
}

// parseExpiryCase validates and extracts one case entry. A missing `expiry`
// key is nil.
func parseExpiryCase(item any) (expiryCase, error) {
	obj, ok := item.(map[string]any)
	if !ok {
		return expiryCase{}, errors.New("expected a JSON object")
	}
	name, ok := obj["name"].(string)
	if !ok {
		return expiryCase{}, errors.New("\"name\" must be a string")
	}
	observed, ok := obj["observed_version"].(string)
	if !ok {
		return expiryCase{}, errors.New("\"observed_version\" must be a string")
	}
	return expiryCase{Name: name, Expiry: obj["expiry"], ObservedVersion: observed}, nil
}

// parseExpiryNamedObject validates and extracts one objects entry.
func parseExpiryNamedObject(item any) (expiryNamedObject, error) {
	obj, ok := item.(map[string]any)
	if !ok {
		return expiryNamedObject{}, errors.New("expected a JSON object")
	}
	name, ok := obj["name"].(string)
	if !ok {
		return expiryNamedObject{}, errors.New("\"name\" must be a string")
	}
	neq, ok := obj["tool_version_neq"].(string)
	if !ok {
		return expiryNamedObject{}, errors.New("\"tool_version_neq\" must be a string")
	}
	return expiryNamedObject{Name: name, ToolVersionNeq: neq}, nil
}
