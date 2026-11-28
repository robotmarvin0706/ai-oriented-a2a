package main

// `repro` subcommand: the non-normative fast-path receiver convention of
// docs/PREREG_BUDGET.md §5.3 and §6.1-§6.4, driven from a JSON cases file.
//
// This helper is NON-NORMATIVE. The rules it exercises live in repro.go and are
// a receiver convention used by the budget experiment (arms D1 and D2) only;
// they are not part of SPEC.md and not part of the wire protocol. Nothing is
// added to the v0.4 wire format and no receiver is required to apply them.
//
// CLI:
//
//	<binary> repro --cases <file.json>
//
// Input (decoded with decodeJSON, so numbers stay json.Number). All four arrays
// are optional; a missing array is empty:
//
//	{"route_cases":      [{"name": "s", "packet": <any JSON>,
//	                       "episodes": [true, false],
//	                       "flagged_sources": ["peer:x"], "guard": true}],
//	 "threshold_cases":  [{"name": "s", "reference": 0.5, "value": 0.9}],
//	 "spot_check_cases": [{"name": "s", "has_params": true, "successes": 4,
//	                       "absorb_tokens": 500, "spot_tokens": 900}],
//	 "probation_cases":  [{"name": "s", "reference": 0.5, "value": null,
//	                       "observed": [true, false]}]}
//
// Field rules: `name` is a required string everywhere. route: `packet` is any
// JSON value (absent = null), `episodes` an array of booleans (absent = empty),
// `flagged_sources` an array of strings (absent = empty), `guard` a boolean
// (absent = true). threshold and probation: `reference` is a required number,
// `value` a number or null (absent = null), `observed` an array of booleans
// (absent = empty). spot_check: `has_params` is a required boolean and
// `successes`, `absorb_tokens`, `spot_tokens` are required JSON integers.
//
// Output on stdout, one line of key-sorted JSON, always all four arrays in
// input order (`[]` when empty):
//
//	{"route_cases": [{"name": "s", "route": "...", "code": string|null,
//	                  "value": number|null, "reference": number|null}],
//	 "threshold_cases": [{"name": "s", "theta": number}],
//	 "spot_check_cases": [{"name": "s", "install": bool, "reason": "...",
//	                       "flag_source": bool, "budget_rejection": bool}],
//	 "probation_cases": [{"name": "s", "theta": number, "observed_sr": number,
//	                      "rolled_back": bool, "reason": "...",
//	                      "flag_source": bool}]}
//
// Numbers are emitted in shortest round-trip form, so they decode back to the
// same float64; nothing is rounded.

import (
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
)

// reproOptions is the parsed `repro` configuration.
type reproOptions struct {
	CasesPath string
}

// reproRouteCase is one entry of the route_cases array.
type reproRouteCase struct {
	Name           string
	Packet         any
	Episodes       []bool
	FlaggedSources []string
	Guard          bool
}

// reproThresholdCase is one entry of the threshold_cases array.
type reproThresholdCase struct {
	Name      string
	Reference float64
	Value     *float64
}

// reproSpotCheckCase is one entry of the spot_check_cases array.
type reproSpotCheckCase struct {
	Name         string
	HasParams    bool
	Successes    int
	AbsorbTokens int
	SpotTokens   int
}

// reproProbationCase is one entry of the probation_cases array.
type reproProbationCase struct {
	Name      string
	Reference float64
	Value     *float64
	Observed  []bool
}

// reproCases is the parsed cases document; every array is optional in the
// input and nil when missing.
type reproCases struct {
	RouteCases     []reproRouteCase
	ThresholdCases []reproThresholdCase
	SpotCheckCases []reproSpotCheckCase
	ProbationCases []reproProbationCase
}

// runRepro implements the `repro` subcommand; it returns the process exit code.
// Bad flags exit 2, an unusable file exits 1.
func runRepro(args []string, stdout, stderr io.Writer) int {
	opts, err := parseReproArgs(args)
	if err != nil {
		if errors.Is(err, flag.ErrHelp) {
			fmt.Fprint(stdout, usage)
			return 0
		}
		fmt.Fprintf(stderr, "a2a-go repro: %v\n", err)
		return 2
	}
	out, err := reproReport(opts)
	if err != nil {
		fmt.Fprintf(stderr, "a2a-go repro: %v\n", err)
		return 1
	}
	if _, err := fmt.Fprintf(stdout, "%s\n", out); err != nil {
		fmt.Fprintf(stderr, "a2a-go repro: %v\n", err)
		return 1
	}
	return 0
}

// parseReproArgs parses the `repro` flags.
func parseReproArgs(args []string) (*reproOptions, error) {
	fs := flag.NewFlagSet("repro", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	casesPath := fs.String("cases", "", "path to the repro cases JSON file (required)")
	if err := fs.Parse(args); err != nil {
		return nil, err
	}
	if fs.NArg() > 0 {
		return nil, fmt.Errorf("unexpected argument %q", fs.Arg(0))
	}
	if *casesPath == "" {
		return nil, errors.New("--cases is required")
	}
	return &reproOptions{CasesPath: *casesPath}, nil
}

// reproReport loads the cases file and returns the JSON document for stdout.
func reproReport(opts *reproOptions) ([]byte, error) {
	raw, err := os.ReadFile(opts.CasesPath)
	if err != nil {
		return nil, fmt.Errorf("read cases: %w", err)
	}
	cases, err := parseReproFile(raw)
	if err != nil {
		return nil, fmt.Errorf("cases %s: %w", opts.CasesPath, err)
	}
	return canonicalJSON(map[string]any{
		"route_cases":      reproRouteResults(cases.RouteCases),
		"threshold_cases":  reproThresholdResults(cases.ThresholdCases),
		"spot_check_cases": reproSpotCheckResults(cases.SpotCheckCases),
		"probation_cases":  reproProbationResults(cases.ProbationCases),
	})
}

// reproRouteResults routes every candidate (§6.3) and renders the results.
func reproRouteResults(cases []reproRouteCase) []any {
	out := make([]any, 0, len(cases))
	for _, c := range cases {
		flagged := make(map[string]bool, len(c.FlaggedSources))
		for _, source := range c.FlaggedSources {
			flagged[source] = true
		}
		route := routeForPacket(c.Packet, c.Episodes, flagged, c.Guard)
		out = append(out, map[string]any{
			"name":      c.Name,
			"route":     route.Route,
			"code":      reproOptionalString(route.Code),
			"value":     reproOptionalFloat(route.Value),
			"reference": reproOptionalFloat(route.Reference),
		})
	}
	return out
}

// reproThresholdResults renders the §6.4 probation thresholds.
func reproThresholdResults(cases []reproThresholdCase) []any {
	out := make([]any, 0, len(cases))
	for _, c := range cases {
		out = append(out, map[string]any{
			"name":  c.Name,
			"theta": probationThreshold(c.Reference, c.Value),
		})
	}
	return out
}

// reproSpotCheckResults renders the §6.4 D2 spot-check decisions.
func reproSpotCheckResults(cases []reproSpotCheckCase) []any {
	out := make([]any, 0, len(cases))
	for _, c := range cases {
		decision := spotCheckDecision(c.HasParams, c.Successes, c.AbsorbTokens, c.SpotTokens)
		out = append(out, map[string]any{
			"name":             c.Name,
			"install":          decision.Install,
			"reason":           decision.Reason,
			"flag_source":      decision.FlagSource,
			"budget_rejection": decision.BudgetRejection,
		})
	}
	return out
}

// reproProbationResults renders the §6.4 probation verdicts.
func reproProbationResults(cases []reproProbationCase) []any {
	out := make([]any, 0, len(cases))
	for _, c := range cases {
		verdict := probationVerdict(c.Reference, c.Value, c.Observed)
		out = append(out, map[string]any{
			"name":        c.Name,
			"theta":       verdict.Theta,
			"observed_sr": verdict.ObservedSR,
			"rolled_back": verdict.RolledBack,
			"reason":      verdict.Reason,
			"flag_source": verdict.FlagSource,
		})
	}
	return out
}

// reproOptionalString renders a nullable string column.
func reproOptionalString(s *string) any {
	if s == nil {
		return nil
	}
	return *s
}

// reproOptionalFloat renders a nullable number column. A float64 always
// encodes in shortest round-trip form, so the value decodes back unchanged.
func reproOptionalFloat(f *float64) any {
	if f == nil {
		return nil
	}
	return *f
}

// parseReproFile decodes the cases document. Every array is optional.
func parseReproFile(raw []byte) (reproCases, error) {
	v, err := decodeJSON(raw)
	if err != nil {
		return reproCases{}, err
	}
	doc, ok := v.(map[string]any)
	if !ok {
		return reproCases{}, errors.New("expected a JSON object with the repro case arrays")
	}
	var cases reproCases
	if items, present, err := reproSection(doc, "route_cases"); err != nil {
		return reproCases{}, err
	} else if present {
		cases.RouteCases = make([]reproRouteCase, 0, len(items))
		for i, item := range items {
			c, err := parseReproRouteCase(item)
			if err != nil {
				return reproCases{}, fmt.Errorf("route_cases[%d]: %w", i, err)
			}
			cases.RouteCases = append(cases.RouteCases, c)
		}
	}
	if items, present, err := reproSection(doc, "threshold_cases"); err != nil {
		return reproCases{}, err
	} else if present {
		cases.ThresholdCases = make([]reproThresholdCase, 0, len(items))
		for i, item := range items {
			c, err := parseReproThresholdCase(item)
			if err != nil {
				return reproCases{}, fmt.Errorf("threshold_cases[%d]: %w", i, err)
			}
			cases.ThresholdCases = append(cases.ThresholdCases, c)
		}
	}
	if items, present, err := reproSection(doc, "spot_check_cases"); err != nil {
		return reproCases{}, err
	} else if present {
		cases.SpotCheckCases = make([]reproSpotCheckCase, 0, len(items))
		for i, item := range items {
			c, err := parseReproSpotCheckCase(item)
			if err != nil {
				return reproCases{}, fmt.Errorf("spot_check_cases[%d]: %w", i, err)
			}
			cases.SpotCheckCases = append(cases.SpotCheckCases, c)
		}
	}
	if items, present, err := reproSection(doc, "probation_cases"); err != nil {
		return reproCases{}, err
	} else if present {
		cases.ProbationCases = make([]reproProbationCase, 0, len(items))
		for i, item := range items {
			c, err := parseReproProbationCase(item)
			if err != nil {
				return reproCases{}, fmt.Errorf("probation_cases[%d]: %w", i, err)
			}
			cases.ProbationCases = append(cases.ProbationCases, c)
		}
	}
	return cases, nil
}

// reproSection returns one optional top-level array of the cases document.
func reproSection(doc map[string]any, name string) ([]any, bool, error) {
	raw, present := doc[name]
	if !present {
		return nil, false, nil
	}
	items, ok := raw.([]any)
	if !ok {
		return nil, false, fmt.Errorf("%q must be an array", name)
	}
	return items, true, nil
}

// reproCaseObject requires one array entry to be a JSON object.
func reproCaseObject(item any) (map[string]any, error) {
	obj, ok := item.(map[string]any)
	if !ok {
		return nil, errors.New("expected a JSON object")
	}
	return obj, nil
}

// reproCaseName extracts the required `name` string of one case.
func reproCaseName(obj map[string]any) (string, error) {
	name, ok := obj["name"].(string)
	if !ok {
		return "", errors.New("\"name\" must be a string")
	}
	return name, nil
}

// reproBoolArray converts a JSON array of booleans.
func reproBoolArray(v any, field string) ([]bool, error) {
	items, ok := v.([]any)
	if !ok {
		return nil, fmt.Errorf("%q must be an array of booleans", field)
	}
	out := make([]bool, 0, len(items))
	for _, item := range items {
		b, ok := item.(bool)
		if !ok {
			return nil, fmt.Errorf("%q must contain only booleans", field)
		}
		out = append(out, b)
	}
	return out, nil
}

// reproStringArray converts a JSON array of strings.
func reproStringArray(v any, field string) ([]string, error) {
	items, ok := v.([]any)
	if !ok {
		return nil, fmt.Errorf("%q must be an array of strings", field)
	}
	out := make([]string, 0, len(items))
	for _, item := range items {
		s, ok := item.(string)
		if !ok {
			return nil, fmt.Errorf("%q must contain only strings", field)
		}
		out = append(out, s)
	}
	return out, nil
}

// reproNumber decodes a required JSON number field as a float64.
func reproNumber(v any, field string) (float64, error) {
	num, ok := jsonNumber(v)
	if !ok {
		return 0, fmt.Errorf("%q must be a number", field)
	}
	f, err := num.Float64()
	if err != nil {
		return 0, fmt.Errorf("%q is out of range for a float64", field)
	}
	return f, nil
}

// reproOptionalNumber decodes a JSON number or null field; absent and null are
// both nil.
func reproOptionalNumber(v any, field string) (*float64, error) {
	if v == nil {
		return nil, nil
	}
	f, err := reproNumber(v, field)
	if err != nil {
		return nil, err
	}
	return &f, nil
}

// reproJSONInt decodes a required JSON integer field as an int.
func reproJSONInt(v any, field string) (int, error) {
	value, ok := parseJSONInteger(v)
	if !ok {
		return 0, fmt.Errorf("%q must be a JSON integer", field)
	}
	if !value.IsInt64() {
		return 0, fmt.Errorf("%q is out of range for an int", field)
	}
	return int(value.Int64()), nil
}

// parseReproRouteCase validates and extracts one route_cases entry.
func parseReproRouteCase(item any) (reproRouteCase, error) {
	obj, err := reproCaseObject(item)
	if err != nil {
		return reproRouteCase{}, err
	}
	name, err := reproCaseName(obj)
	if err != nil {
		return reproRouteCase{}, err
	}
	out := reproRouteCase{Name: name, Packet: obj["packet"], Guard: true}
	if raw, present := obj["episodes"]; present {
		episodes, err := reproBoolArray(raw, "episodes")
		if err != nil {
			return reproRouteCase{}, err
		}
		out.Episodes = episodes
	}
	if raw, present := obj["flagged_sources"]; present {
		sources, err := reproStringArray(raw, "flagged_sources")
		if err != nil {
			return reproRouteCase{}, err
		}
		out.FlaggedSources = sources
	}
	if raw, present := obj["guard"]; present {
		guard, ok := raw.(bool)
		if !ok {
			return reproRouteCase{}, errors.New("\"guard\" must be a boolean")
		}
		out.Guard = guard
	}
	return out, nil
}

// parseReproThresholdCase validates and extracts one threshold_cases entry.
func parseReproThresholdCase(item any) (reproThresholdCase, error) {
	obj, err := reproCaseObject(item)
	if err != nil {
		return reproThresholdCase{}, err
	}
	name, err := reproCaseName(obj)
	if err != nil {
		return reproThresholdCase{}, err
	}
	reference, err := reproNumber(obj["reference"], "reference")
	if err != nil {
		return reproThresholdCase{}, err
	}
	value, err := reproOptionalNumber(obj["value"], "value")
	if err != nil {
		return reproThresholdCase{}, err
	}
	return reproThresholdCase{Name: name, Reference: reference, Value: value}, nil
}

// parseReproSpotCheckCase validates and extracts one spot_check_cases entry.
func parseReproSpotCheckCase(item any) (reproSpotCheckCase, error) {
	obj, err := reproCaseObject(item)
	if err != nil {
		return reproSpotCheckCase{}, err
	}
	name, err := reproCaseName(obj)
	if err != nil {
		return reproSpotCheckCase{}, err
	}
	hasParams, ok := obj["has_params"].(bool)
	if !ok {
		return reproSpotCheckCase{}, errors.New("\"has_params\" must be a boolean")
	}
	successes, err := reproJSONInt(obj["successes"], "successes")
	if err != nil {
		return reproSpotCheckCase{}, err
	}
	absorbTokens, err := reproJSONInt(obj["absorb_tokens"], "absorb_tokens")
	if err != nil {
		return reproSpotCheckCase{}, err
	}
	spotTokens, err := reproJSONInt(obj["spot_tokens"], "spot_tokens")
	if err != nil {
		return reproSpotCheckCase{}, err
	}
	return reproSpotCheckCase{
		Name:         name,
		HasParams:    hasParams,
		Successes:    successes,
		AbsorbTokens: absorbTokens,
		SpotTokens:   spotTokens,
	}, nil
}

// parseReproProbationCase validates and extracts one probation_cases entry.
func parseReproProbationCase(item any) (reproProbationCase, error) {
	obj, err := reproCaseObject(item)
	if err != nil {
		return reproProbationCase{}, err
	}
	name, err := reproCaseName(obj)
	if err != nil {
		return reproProbationCase{}, err
	}
	reference, err := reproNumber(obj["reference"], "reference")
	if err != nil {
		return reproProbationCase{}, err
	}
	value, err := reproOptionalNumber(obj["value"], "value")
	if err != nil {
		return reproProbationCase{}, err
	}
	out := reproProbationCase{Name: name, Reference: reference, Value: value}
	if raw, present := obj["observed"]; present {
		observed, err := reproBoolArray(raw, "observed")
		if err != nil {
			return reproProbationCase{}, err
		}
		out.Observed = observed
	}
	return out, nil
}
