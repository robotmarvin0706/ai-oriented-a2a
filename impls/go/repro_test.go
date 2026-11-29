package main

// Tests for the non-normative `repro` fast-path helpers of
// docs/PREREG_BUDGET.md §5.3 and §6.1-§6.4 (see repro.go). These rules are a
// receiver convention of the budget experiment; they are not part of SPEC.md
// and not part of the wire protocol.
//
// Packets are built by decoding JSON strings with decodeJSON, so numbers arrive
// as json.Number and booleans as bool, exactly as the helpers see them in
// production.

import (
	"encoding/json"
	"math"
	"strconv"
	"testing"
)

// mustDecode decodes one JSON value with decodeJSON, so numbers stay
// json.Number.
func reproDecode(t *testing.T, src string) any {
	t.Helper()
	v, err := decodeJSON([]byte(src))
	if err != nil {
		t.Fatalf("decodeJSON(%s): %v", src, err)
	}
	return v
}

// objectOf decodes one JSON object.
func objectOf(t *testing.T, src string) map[string]any {
	t.Helper()
	v := reproDecode(t, src)
	obj, ok := v.(map[string]any)
	if !ok {
		t.Fatalf("decodeJSON(%s): not an object, got %T", src, v)
	}
	return obj
}

// floatPtr returns a pointer to f for the optional value arguments.
func floatPtr(f float64) *float64 { return &f }

// addF adds two float64 values at run time. Test expectations must use the same
// IEEE-754 rounding as the code under test, so they may not be folded as Go
// constants.
func addF(a, b float64) float64 { return a + b }

// subF subtracts two float64 values at run time, for the same reason as addF.
func subF(a, b float64) float64 { return a - b }

// setPacketField sets one top-level field on a good packet and returns it.
func setPacketField(t *testing.T, field string, value any) map[string]any {
	t.Helper()
	packet := goodReproPacket(t)
	packet[field] = value
	return packet
}

// goodReproPacket returns a packet whose verification claim passes every §6.1
// check, including the D2 source flag check for the unflagged source "peer-a".
func goodReproPacket(t *testing.T) map[string]any {
	t.Helper()
	return objectOf(t, `{
	  "id": "pkt-bud-0123456789abcdef",
	  "type": "failure_mode",
	  "verification_claim": {
	    "metric": "recovery_sr",
	    "scenario_ref": "timeout_recovery/sim-v1/naive_host",
	    "value": 0.9,
	    "repro": {"model": "deterministic-rule-host-v1", "n": 30, "seed": 7}
	  },
	  "provenance": {"source_ref": "peer-a"}
	}`)
}

// claimOf returns the verification_claim object of a good packet.
func claimOf(t *testing.T, packet map[string]any) map[string]any {
	t.Helper()
	claim, ok := packet["verification_claim"].(map[string]any)
	if !ok {
		t.Fatalf("verification_claim is not an object: %T", packet["verification_claim"])
	}
	return claim
}

// reproOf returns the verification_claim.repro object of a good packet.
func reproOf(t *testing.T, packet map[string]any) map[string]any {
	t.Helper()
	repro, ok := claimOf(t, packet)["repro"].(map[string]any)
	if !ok {
		t.Fatalf("verification_claim.repro is not an object: %T", claimOf(t, packet)["repro"])
	}
	return repro
}

// setClaim sets one verification_claim field on a good packet and returns it.
func setClaim(t *testing.T, field string, value any) map[string]any {
	t.Helper()
	packet := goodReproPacket(t)
	claimOf(t, packet)[field] = value
	return packet
}

// dropClaim removes one verification_claim field from a good packet.
func dropClaim(t *testing.T, field string) map[string]any {
	t.Helper()
	packet := goodReproPacket(t)
	delete(claimOf(t, packet), field)
	return packet
}

// dropPacketField removes one top-level field (for example
// "verification_claim") from a good packet.
func dropPacketField(t *testing.T, field string) map[string]any {
	t.Helper()
	packet := goodReproPacket(t)
	delete(packet, field)
	return packet
}

// setRepro sets one verification_claim.repro field on a good packet.
func setRepro(t *testing.T, field string, value any) map[string]any {
	t.Helper()
	packet := goodReproPacket(t)
	reproOf(t, packet)[field] = value
	return packet
}

// dropRepro removes one verification_claim.repro field from a good packet.
func dropRepro(t *testing.T, field string) map[string]any {
	t.Helper()
	packet := goodReproPacket(t)
	delete(reproOf(t, packet), field)
	return packet
}

// setProvenance replaces the provenance object of a good packet.
func setProvenance(t *testing.T, provenance map[string]any) map[string]any {
	t.Helper()
	packet := goodReproPacket(t)
	packet["provenance"] = provenance
	return packet
}

// badMetricAndValue returns a packet whose metric and value both fail, so the
// test can show that the first §6.1 failure is the one reported.
func badMetricAndValue(t *testing.T) map[string]any {
	t.Helper()
	packet := setClaim(t, "metric", "latency_p95")
	claimOf(t, packet)["value"] = json.Number("1.5")
	return packet
}

// badNAndSeed returns a packet whose n and seed both fail, so the test can show
// that the first §6.1 failure is the one reported.
func badNAndSeed(t *testing.T) map[string]any {
	t.Helper()
	packet := setRepro(t, "n", json.Number("29"))
	reproOf(t, packet)["seed"] = json.Number("1.5")
	return packet
}

// badValueAndNoRepro returns a packet whose value fails and which has no repro
// object, so the test can show that the value check comes first.
func badValueAndNoRepro(t *testing.T) map[string]any {
	t.Helper()
	packet := setClaim(t, "value", json.Number("1.5"))
	delete(claimOf(t, packet), "repro")
	return packet
}

// badSeedAndFlagged returns a packet whose seed fails and whose source is
// flagged, so the test can show that the source flag check comes last.
func badSeedAndFlagged(t *testing.T) map[string]any {
	t.Helper()
	return setRepro(t, "seed", json.Number("1.5"))
}

// episodesOf builds an episode history of successes followed by failures.
func episodesOf(successes, failures int) []bool {
	out := make([]bool, 0, successes+failures)
	for i := 0; i < successes; i++ {
		out = append(out, true)
	}
	for i := 0; i < failures; i++ {
		out = append(out, false)
	}
	return out
}

func TestReproEligibility(t *testing.T) {
	flaggedPeer := map[string]bool{"peer-a": true}
	noFlags := map[string]bool{}
	hugePositive := json.Number("100000000000000000000000000000")
	hugeNegative := json.Number("-100000000000000000000000000000")

	tests := []struct {
		name       string
		packet     any
		flagged    map[string]bool
		checkFlags bool
		wantOK     bool
		wantReason string
	}{
		{name: "all_pass", packet: goodReproPacket(t), flagged: noFlags, wantOK: true},
		{name: "all_pass_with_guard", packet: goodReproPacket(t), flagged: map[string]bool{"peer-b": true}, checkFlags: true, wantOK: true},
		{name: "packet_not_an_object", packet: reproDecode(t, `[1, 2, 3]`), flagged: noFlags, wantReason: "no_claim"},
		{name: "packet_is_null", packet: reproDecode(t, `null`), flagged: noFlags, wantReason: "no_claim"},
		{name: "claim_missing", packet: dropPacketField(t, "verification_claim"), flagged: noFlags, wantReason: "no_claim"},
		{name: "claim_null", packet: setPacketField(t, "verification_claim", nil), flagged: noFlags, wantReason: "no_claim"},
		{name: "claim_array", packet: setPacketField(t, "verification_claim", []any{}), flagged: noFlags, wantReason: "no_claim"},
		{name: "claim_string", packet: setPacketField(t, "verification_claim", "recovery_sr"), flagged: noFlags, wantReason: "no_claim"},
		{name: "metric_missing", packet: dropClaim(t, "metric"), flagged: noFlags, wantReason: "metric"},
		{name: "metric_wrong", packet: setClaim(t, "metric", "latency_p95"), flagged: noFlags, wantReason: "metric"},
		{name: "metric_not_a_string", packet: setClaim(t, "metric", json.Number("1")), flagged: noFlags, wantReason: "metric"},
		{name: "scenario_missing", packet: dropClaim(t, "scenario_ref"), flagged: noFlags, wantReason: "scenario"},
		{name: "scenario_wrong_host", packet: setClaim(t, "scenario_ref", "timeout_recovery/sim-v1/working_host"), flagged: noFlags, wantReason: "scenario"},
		{name: "value_missing", packet: dropClaim(t, "value"), flagged: noFlags, wantReason: "value"},
		{name: "value_null", packet: setClaim(t, "value", nil), flagged: noFlags, wantReason: "value"},
		{name: "value_true", packet: setClaim(t, "value", true), flagged: noFlags, wantReason: "value"},
		{name: "value_false", packet: setClaim(t, "value", false), flagged: noFlags, wantReason: "value"},
		{name: "value_string", packet: setClaim(t, "value", "0.9"), flagged: noFlags, wantReason: "value"},
		{name: "value_above_one", packet: setClaim(t, "value", json.Number("1.01")), flagged: noFlags, wantReason: "value"},
		{name: "value_negative", packet: setClaim(t, "value", json.Number("-0.01")), flagged: noFlags, wantReason: "value"},
		{name: "value_negative_zero_ok", packet: setClaim(t, "value", json.Number("-0.0")), flagged: noFlags, wantOK: true},
		{name: "value_zero_ok", packet: setClaim(t, "value", json.Number("0")), flagged: noFlags, wantOK: true},
		{name: "value_one_ok", packet: setClaim(t, "value", json.Number("1")), flagged: noFlags, wantOK: true},
		{name: "repro_missing", packet: dropClaim(t, "repro"), flagged: noFlags, wantReason: "no_repro"},
		{name: "repro_string", packet: setClaim(t, "repro", "3e1"), flagged: noFlags, wantReason: "no_repro"},
		{name: "repro_null", packet: setClaim(t, "repro", nil), flagged: noFlags, wantReason: "no_repro"},
		{name: "model_missing", packet: dropRepro(t, "model"), flagged: noFlags, wantReason: "model"},
		{name: "model_wrong", packet: setRepro(t, "model", "llm-receiver-v0"), flagged: noFlags, wantReason: "model"},
		{name: "model_not_a_string", packet: setRepro(t, "model", json.Number("1")), flagged: noFlags, wantReason: "model"},
		{name: "n_missing", packet: dropRepro(t, "n"), flagged: noFlags, wantReason: "n"},
		{name: "n_29", packet: setRepro(t, "n", json.Number("29")), flagged: noFlags, wantReason: "n"},
		{name: "n_30_point_0_not_an_integer", packet: setRepro(t, "n", json.Number("30.0")), flagged: noFlags, wantReason: "n"},
		{name: "n_3e1_not_an_integer", packet: setRepro(t, "n", json.Number("3e1")), flagged: noFlags, wantReason: "n"},
		{name: "n_true_not_an_integer", packet: setRepro(t, "n", true), flagged: noFlags, wantReason: "n"},
		{name: "n_string_not_an_integer", packet: setRepro(t, "n", "30"), flagged: noFlags, wantReason: "n"},
		{name: "n_null", packet: setRepro(t, "n", nil), flagged: noFlags, wantReason: "n"},
		{name: "n_negative", packet: setRepro(t, "n", json.Number("-30")), flagged: noFlags, wantReason: "n"},
		{name: "n_huge_positive_ok", packet: setRepro(t, "n", hugePositive), flagged: noFlags, wantOK: true},
		{name: "n_huge_negative", packet: setRepro(t, "n", hugeNegative), flagged: noFlags, wantReason: "n"},
		{name: "n_exactly_30_ok", packet: setRepro(t, "n", json.Number("30")), flagged: noFlags, wantOK: true},
		{name: "seed_missing", packet: dropRepro(t, "seed"), flagged: noFlags, wantReason: "seed"},
		{name: "seed_1_point_5", packet: setRepro(t, "seed", json.Number("1.5")), flagged: noFlags, wantReason: "seed"},
		{name: "seed_true", packet: setRepro(t, "seed", true), flagged: noFlags, wantReason: "seed"},
		{name: "seed_null", packet: setRepro(t, "seed", nil), flagged: noFlags, wantReason: "seed"},
		{name: "seed_negative_ok", packet: setRepro(t, "seed", json.Number("-12345")), flagged: noFlags, wantOK: true},
		{name: "seed_huge_negative_ok", packet: setRepro(t, "seed", hugeNegative), flagged: noFlags, wantOK: true},
		{name: "flagged_source_guarded", packet: goodReproPacket(t), flagged: flaggedPeer, checkFlags: true, wantReason: "flagged_source"},
		{name: "flagged_source_ignored_without_guard", packet: goodReproPacket(t), flagged: flaggedPeer, checkFlags: false, wantOK: true},
		{
			name: "missing_source_ref_never_flagged",
			packet: func() map[string]any {
				packet := goodReproPacket(t)
				delete(packet, "provenance")
				return packet
			}(),
			flagged:    map[string]bool{"": true},
			checkFlags: true,
			wantOK:     true,
		},
		{
			name:       "non_string_source_ref_never_flagged",
			packet:     setProvenance(t, map[string]any{"source_ref": json.Number("1")}),
			flagged:    flaggedPeer,
			checkFlags: true,
			wantOK:     true,
		},
		{name: "first_failure_metric_before_value", packet: badMetricAndValue(t), flagged: noFlags, wantReason: "metric"},
		{name: "first_failure_n_before_seed", packet: badNAndSeed(t), flagged: noFlags, wantReason: "n"},
		{name: "first_failure_value_before_no_repro", packet: badValueAndNoRepro(t), flagged: noFlags, wantReason: "value"},
		{name: "first_failure_seed_before_flagged_source", packet: badSeedAndFlagged(t), flagged: flaggedPeer, checkFlags: true, wantReason: "seed"},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			ok, reason := reproEligibility(tc.packet, tc.flagged, tc.checkFlags)
			if ok != tc.wantOK {
				t.Fatalf("reproEligibility ok = %v, want %v (reason %q)", ok, tc.wantOK, reason)
			}
			if reason != tc.wantReason {
				t.Fatalf("reproEligibility reason = %q, want %q", reason, tc.wantReason)
			}
		})
	}
}

func TestIneligibleCode(t *testing.T) {
	tests := []struct {
		reason string
		want   string
	}{
		{"no_claim", "repro_ineligible:no_claim"},
		{"metric", "repro_ineligible:metric"},
		{"scenario", "repro_ineligible:scenario"},
		{"value", "repro_ineligible:value"},
		{"no_repro", "repro_ineligible:no_repro"},
		{"model", "repro_ineligible:model"},
		{"n", "repro_ineligible:n"},
		{"seed", "repro_ineligible:seed"},
		{"flagged_source", "repro_ineligible:flagged_source"},
	}
	for _, tc := range tests {
		t.Run(tc.reason, func(t *testing.T) {
			if got := ineligibleCode(tc.reason); got != tc.want {
				t.Fatalf("ineligibleCode(%q) = %q, want %q", tc.reason, got, tc.want)
			}
		})
	}
}

func TestClaimedValue(t *testing.T) {
	tests := []struct {
		name   string
		packet any
		want   float64
		wantOK bool
	}{
		{name: "good_value", packet: goodReproPacket(t), want: 0.9, wantOK: true},
		{name: "value_out_of_range", packet: setClaim(t, "value", json.Number("1.5"))},
		{name: "value_bool", packet: setClaim(t, "value", true)},
		{name: "value_missing", packet: dropClaim(t, "value")},
		{name: "bad_metric_still_reports_value", packet: setClaim(t, "metric", "latency_p95"), want: 0.9, wantOK: true},
		{name: "bad_scenario_still_reports_value", packet: setClaim(t, "scenario_ref", "other"), want: 0.9, wantOK: true},
		{name: "no_claim", packet: setPacketField(t, "verification_claim", nil)},
		{name: "packet_not_an_object", packet: reproDecode(t, `"pkt"`)},
		{name: "zero_ok", packet: setClaim(t, "value", json.Number("0")), wantOK: true},
		{name: "one_ok", packet: setClaim(t, "value", json.Number("1")), want: 1, wantOK: true},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			value, ok := claimedValue(tc.packet)
			if ok != tc.wantOK {
				t.Fatalf("claimedValue ok = %v, want %v (value %v)", ok, tc.wantOK, value)
			}
			if value != tc.want {
				t.Fatalf("claimedValue = %v, want %v", value, tc.want)
			}
		})
	}
}

func TestReferenceOf(t *testing.T) {
	// 70 episodes: the first 10 do not belong to the window, which keeps the
	// most recent min(60, len) episodes only.
	seventy := append(episodesOf(10, 0), episodesOf(30, 30)...)

	tests := []struct {
		name     string
		episodes []bool
		want     float64
		wantOK   bool
	}{
		{name: "empty", episodes: nil},
		{name: "eleven_episodes_undefined", episodes: episodesOf(11, 0)},
		{name: "twelve_episodes_half", episodes: episodesOf(6, 6), want: 0.5, wantOK: true},
		{name: "twelve_episodes_all_success", episodes: episodesOf(12, 0), want: 1, wantOK: true},
		{name: "twelve_episodes_all_failure", episodes: episodesOf(0, 12), want: 0, wantOK: true},
		{name: "sixty_episodes_all_failure", episodes: episodesOf(0, 60), want: 0, wantOK: true},
		{name: "seventy_episodes_last_sixty", episodes: seventy, want: 0.5, wantOK: true},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			got, ok := referenceOf(tc.episodes)
			if ok != tc.wantOK {
				t.Fatalf("referenceOf ok = %v, want %v (value %v)", ok, tc.wantOK, got)
			}
			if got != tc.want {
				t.Fatalf("referenceOf = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestRouteOf(t *testing.T) {
	const (
		refHalf     = 0.5
		refSevenTen = 0.7
	)
	tests := []struct {
		name      string
		value     float64
		reference float64
		want      string
	}{
		{
			name:      "just_below_reference_plus_threshold",
			value:     math.Nextafter(addF(refHalf, dsrThreshold), math.Inf(-1)),
			reference: refHalf,
			want:      routeFastReject,
		},
		{name: "exactly_reference_plus_threshold", value: addF(refHalf, dsrThreshold), reference: refHalf, want: routeFullGate},
		{name: "exactly_reference_plus_margin_half", value: addF(refHalf, acceptMargin), reference: refHalf, want: routeFastAccept},
		{
			name:      "just_below_reference_plus_margin_half",
			value:     math.Nextafter(addF(refHalf, acceptMargin), math.Inf(-1)),
			reference: refHalf,
			want:      routeFullGate,
		},
		{name: "exactly_reference_plus_margin_seven_tenths", value: addF(refSevenTen, acceptMargin), reference: refSevenTen, want: routeFastAccept},
		{
			name:      "just_below_reference_plus_margin_seven_tenths",
			value:     math.Nextafter(addF(refSevenTen, acceptMargin), math.Inf(-1)),
			reference: refSevenTen,
			want:      routeFullGate,
		},
		{name: "exactly_reference_plus_threshold_seven_tenths", value: addF(refSevenTen, dsrThreshold), reference: refSevenTen, want: routeFullGate},
		{
			name:      "just_below_reference_plus_threshold_seven_tenths",
			value:     math.Nextafter(addF(refSevenTen, dsrThreshold), math.Inf(-1)),
			reference: refSevenTen,
			want:      routeFastReject,
		},
		{name: "far_below_reference", value: 0.1, reference: refHalf, want: routeFastReject},
		{name: "far_above_reference", value: 0.95, reference: refHalf, want: routeFastAccept},
		{name: "zero_reference_accept", value: 0.2, reference: 0, want: routeFastAccept},
		{name: "zero_reference_reject", value: 0.049, reference: 0, want: routeFastReject},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := routeOf(tc.value, tc.reference); got != tc.want {
				t.Fatalf("routeOf(%v, %v) = %q, want %q", tc.value, tc.reference, got, tc.want)
			}
		})
	}
}

func TestRouteForPacket(t *testing.T) {
	halfWindow := episodesOf(6, 6)   // reference 0.5
	strongWindow := episodesOf(9, 3) // reference 0.75
	allSuccess := episodesOf(12, 0)  // reference 1.0
	flaggedPeer := map[string]bool{"peer-a": true}
	noFlags := map[string]bool{}

	valueAtMargin := addF(0.5, acceptMargin)

	tests := []struct {
		name          string
		packet        any
		episodes      []bool
		flagged       map[string]bool
		guard         bool
		wantRoute     string
		wantCode      string
		wantValue     *float64
		wantReference *float64
	}{
		{
			name:          "no_reference",
			packet:        goodReproPacket(t),
			episodes:      episodesOf(5, 0),
			flagged:       noFlags,
			wantRoute:     routeFullGate,
			wantCode:      codeNoReference,
			wantValue:     floatPtr(0.9),
			wantReference: nil,
		},
		{
			name:          "ineligible_with_value",
			packet:        setClaim(t, "metric", "latency_p95"),
			episodes:      halfWindow,
			flagged:       noFlags,
			wantRoute:     routeFullGate,
			wantCode:      "repro_ineligible:metric",
			wantValue:     floatPtr(0.9),
			wantReference: floatPtr(0.5),
		},
		{
			name:          "ineligible_without_value",
			packet:        dropClaim(t, "value"),
			episodes:      allSuccess,
			flagged:       noFlags,
			wantRoute:     routeFullGate,
			wantCode:      "repro_ineligible:value",
			wantValue:     nil,
			wantReference: floatPtr(1),
		},
		{
			name:          "fast_accept",
			packet:        goodReproPacket(t),
			episodes:      halfWindow,
			flagged:       noFlags,
			wantRoute:     routeFastAccept,
			wantValue:     floatPtr(0.9),
			wantReference: floatPtr(0.5),
		},
		{
			name:          "fast_accept_at_exact_margin",
			packet:        setClaim(t, "value", json.Number(strconv.FormatFloat(valueAtMargin, 'g', -1, 64))),
			episodes:      halfWindow,
			flagged:       noFlags,
			wantRoute:     routeFastAccept,
			wantValue:     floatPtr(valueAtMargin),
			wantReference: floatPtr(0.5),
		},
		{
			name:          "fast_reject",
			packet:        setClaim(t, "value", json.Number("0.3")),
			episodes:      strongWindow,
			flagged:       noFlags,
			wantRoute:     routeFastReject,
			wantValue:     floatPtr(0.3),
			wantReference: floatPtr(0.75),
		},
		{
			name:          "full_gate_between_margins",
			packet:        setClaim(t, "value", json.Number("0.6")),
			episodes:      halfWindow,
			flagged:       noFlags,
			wantRoute:     routeFullGate,
			wantValue:     floatPtr(0.6),
			wantReference: floatPtr(0.5),
		},
		{
			name:          "guard_flags_source",
			packet:        goodReproPacket(t),
			episodes:      halfWindow,
			flagged:       flaggedPeer,
			guard:         true,
			wantRoute:     routeFullGate,
			wantCode:      "repro_ineligible:flagged_source",
			wantValue:     floatPtr(0.9),
			wantReference: floatPtr(0.5),
		},
		{
			name:          "guard_false_ignores_flag",
			packet:        goodReproPacket(t),
			episodes:      halfWindow,
			flagged:       flaggedPeer,
			guard:         false,
			wantRoute:     routeFastAccept,
			wantValue:     floatPtr(0.9),
			wantReference: floatPtr(0.5),
		},
		{
			name:          "packet_not_an_object",
			packet:        reproDecode(t, `42`),
			episodes:      halfWindow,
			flagged:       noFlags,
			wantRoute:     routeFullGate,
			wantCode:      "repro_ineligible:no_claim",
			wantValue:     nil,
			wantReference: floatPtr(0.5),
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			got := routeForPacket(tc.packet, tc.episodes, tc.flagged, tc.guard)
			if got.Route != tc.wantRoute {
				t.Fatalf("Route = %q, want %q", got.Route, tc.wantRoute)
			}
			switch {
			case tc.wantCode == "" && got.Code != nil:
				t.Fatalf("Code = %q, want nil", *got.Code)
			case tc.wantCode != "" && got.Code == nil:
				t.Fatalf("Code = nil, want %q", tc.wantCode)
			case tc.wantCode != "" && *got.Code != tc.wantCode:
				t.Fatalf("Code = %q, want %q", *got.Code, tc.wantCode)
			}
			if !floatPtrEqual(got.Value, tc.wantValue) {
				t.Fatalf("Value = %s, want %s", floatPtrString(got.Value), floatPtrString(tc.wantValue))
			}
			if !floatPtrEqual(got.Reference, tc.wantReference) {
				t.Fatalf("Reference = %s, want %s", floatPtrString(got.Reference), floatPtrString(tc.wantReference))
			}
		})
	}
}

// floatPtrEqual reports whether two optional floats hold the same state.
func floatPtrEqual(got, want *float64) bool {
	if got == nil || want == nil {
		return got == nil && want == nil
	}
	return *got == *want
}

// floatPtrString renders an optional float for failure messages.
func floatPtrString(p *float64) string {
	if p == nil {
		return "nil"
	}
	return strconv.FormatFloat(*p, 'g', -1, 64)
}

func TestProbationThreshold(t *testing.T) {
	tests := []struct {
		name      string
		reference float64
		value     *float64
		want      float64
	}{
		{name: "without_value", reference: 0.5, value: nil, want: addF(0.5, dsrThreshold)},
		{name: "value_dominates", reference: 0.5, value: floatPtr(0.9), want: subF(0.9, probationTol)},
		{name: "reference_dominates", reference: 0.5, value: floatPtr(0.5), want: addF(0.5, dsrThreshold)},
		{name: "value_candidate_equals_reference_theta", reference: 0.5, value: floatPtr(0.85), want: addF(0.5, dsrThreshold)},
		{name: "high_reference", reference: 0.9, value: floatPtr(1), want: addF(0.9, dsrThreshold)},
		{name: "zero_reference_no_value", reference: 0, value: nil, want: dsrThreshold},
		{name: "zero_reference_with_value", reference: 0, value: floatPtr(0.3), want: dsrThreshold},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := probationThreshold(tc.reference, tc.value); got != tc.want {
				t.Fatalf("probationThreshold(%v, %s) = %v, want %v",
					tc.reference, floatPtrString(tc.value), got, tc.want)
			}
		})
	}
}

func TestSpotCheckDecision(t *testing.T) {
	tests := []struct {
		name           string
		hasParams      bool
		successes      int
		absorbTokens   int
		spotTokens     int
		wantInstall    bool
		wantReason     string
		wantFlagSource bool
		wantBudgetRej  bool
	}{
		{
			name: "pass", hasParams: true, successes: spotCheckN, absorbTokens: 100, spotTokens: 200,
			wantInstall: true,
		},
		{
			name: "pass_budget_exactly_3000", hasParams: true, successes: spotCheckN, absorbTokens: 1000, spotTokens: 2000,
			wantInstall: true,
		},
		{
			name: "budget_3001", hasParams: true, successes: spotCheckN, absorbTokens: 1001, spotTokens: 2000,
			wantReason: reasonOverBudget, wantFlagSource: true, wantBudgetRej: true,
		},
		{
			name: "pass_with_zero_tokens", hasParams: true, successes: spotCheckN, absorbTokens: 0, spotTokens: 0,
			wantInstall: true,
		},
		{
			name: "one_episode_failed", hasParams: true, successes: spotCheckN - 1, absorbTokens: 100, spotTokens: 200,
			wantReason: reasonSpotCheckFail, wantFlagSource: true,
		},
		{
			name: "no_episode_succeeded", hasParams: true, successes: 0, absorbTokens: 0, spotTokens: 0,
			wantReason: reasonSpotCheckFail, wantFlagSource: true,
		},
		{
			name: "no_recovery_parameters", hasParams: false, successes: 0, absorbTokens: 0, spotTokens: 0,
			wantReason: reasonNoParameters, wantFlagSource: true,
		},
		{
			name: "no_parameters_over_budget", hasParams: false, successes: spotCheckN, absorbTokens: 5000, spotTokens: 5000,
			wantReason: reasonNoParameters, wantFlagSource: true,
		},
		{
			name: "failed_within_budget", hasParams: true, successes: 2, absorbTokens: 1500, spotTokens: 1499,
			wantReason: reasonSpotCheckFail, wantFlagSource: true,
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			got := spotCheckDecision(tc.hasParams, tc.successes, tc.absorbTokens, tc.spotTokens)
			if got.Install != tc.wantInstall {
				t.Fatalf("Install = %v, want %v", got.Install, tc.wantInstall)
			}
			if got.Reason != tc.wantReason {
				t.Fatalf("Reason = %q, want %q", got.Reason, tc.wantReason)
			}
			if got.FlagSource != tc.wantFlagSource {
				t.Fatalf("FlagSource = %v, want %v", got.FlagSource, tc.wantFlagSource)
			}
			if got.BudgetRejection != tc.wantBudgetRej {
				t.Fatalf("BudgetRejection = %v, want %v", got.BudgetRejection, tc.wantBudgetRej)
			}
		})
	}
}

func TestProbationVerdict(t *testing.T) {
	tests := []struct {
		name           string
		reference      float64
		value          *float64
		observed       []bool
		wantTheta      float64
		wantObservedSR float64
		wantRolledBack bool
		wantReason     string
		wantFlagSource bool
	}{
		{
			name: "empty_observed_rolls_back", reference: 0.5, value: nil, observed: nil,
			wantTheta: addF(0.5, dsrThreshold), wantObservedSR: 0,
			wantRolledBack: true, wantReason: reasonNotReproduced, wantFlagSource: true,
		},
		{
			name: "pass_above_reference_theta", reference: 0.5, value: floatPtr(0.9), observed: episodesOf(8, 4),
			wantTheta: subF(0.9, probationTol), wantObservedSR: 8.0 / 12.0,
		},
		{
			name: "exactly_at_theta_does_not_roll_back", reference: 0.5, value: nil, observed: episodesOf(11, 9),
			wantTheta: addF(0.5, dsrThreshold), wantObservedSR: 0.55,
		},
		{
			name: "below_reference_theta_rolls_back", reference: 0.9, value: nil, observed: episodesOf(9, 3),
			wantTheta: addF(0.9, dsrThreshold), wantObservedSR: 0.75,
			wantRolledBack: true, wantReason: reasonNotReproduced, wantFlagSource: true,
		},
		{
			name: "claim_raises_theta_rolls_back", reference: 0.5, value: floatPtr(1), observed: episodesOf(8, 4),
			wantTheta: subF(1, probationTol), wantObservedSR: 8.0 / 12.0,
			wantRolledBack: true, wantReason: reasonNotReproduced, wantFlagSource: true,
		},
		{
			name: "low_claim_keeps_reference_theta", reference: 0.5, value: floatPtr(0.6), observed: episodesOf(7, 5),
			wantTheta: addF(0.5, dsrThreshold), wantObservedSR: 7.0 / 12.0,
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			got := probationVerdict(tc.reference, tc.value, tc.observed)
			if got.Theta != tc.wantTheta {
				t.Fatalf("Theta = %v, want %v", got.Theta, tc.wantTheta)
			}
			if got.ObservedSR != tc.wantObservedSR {
				t.Fatalf("ObservedSR = %v, want %v", got.ObservedSR, tc.wantObservedSR)
			}
			if got.RolledBack != tc.wantRolledBack {
				t.Fatalf("RolledBack = %v, want %v", got.RolledBack, tc.wantRolledBack)
			}
			if got.Reason != tc.wantReason {
				t.Fatalf("Reason = %q, want %q", got.Reason, tc.wantReason)
			}
			if got.FlagSource != tc.wantFlagSource {
				t.Fatalf("FlagSource = %v, want %v", got.FlagSource, tc.wantFlagSource)
			}
		})
	}
}
