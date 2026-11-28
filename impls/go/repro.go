package main

// `repro` fast-path helpers: the non-normative receiver convention of
// docs/PREREG_BUDGET.md §5.3 and §6.1-§6.4.
//
// This file is NON-NORMATIVE. The rules implemented here are a receiver
// convention used by the budget experiment (arms D1 and D2) only; they are not
// part of SPEC.md and not part of the wire protocol. Nothing is added to the
// v0.4 wire format: the helpers only read `verification_claim` (and, for the
// source flag check, `provenance.source_ref`) as
// schema/experience-packet.schema.json already declares them.
//
// Pure functions only: no CLI, no I/O, no shared state. Inputs are decoded with
// decodeJSON, so JSON numbers are json.Number and JSON booleans are bool.
//
// §6.1 eligibility, first failing check wins:
//
//	no_claim       verification_claim is not an object
//	metric         metric is not exactly "recovery_sr"
//	scenario       scenario_ref is not exactly the host's scenario id
//	value          value is not a number in [0, 1]
//	no_repro       repro is not an object
//	model          repro.model is not the host's own model name
//	n              repro.n is not an integer >= 30
//	seed           repro.seed is not an integer
//	flagged_source (D2 only) provenance.source_ref is flagged in this run
//
// §6.2 reference SR: the mean success of the last min(60, k) episodes run under
// the currently installed policy, undefined when fewer than 12 have run.
//
// §6.3 routes: v < r + 0.05 is a fast reject, v >= r + 0.20 a fast accept, and
// everything in between goes through the full gate.
//
// §6.4 D2: a fast accept runs SPOT_CHECK_N = 4 spot-check episodes (absorb
// block + 4 episodes <= 3000 tokens) and opens a probation whose threshold is
// theta = max(r + 0.05, v - 0.30); an observed SR below theta rolls back and
// flags the source.

import (
	"math/big"
	"strings"
)

// Claim constants of §5.3 and §6.1.
const (
	reproMetric          = "recovery_sr"
	reproHostScenarioRef = "timeout_recovery/sim-v1/naive_host"
	reproModelName       = "deterministic-rule-host-v1"
	reproMinN            = 30
)

// Fast-path constants of §6.2-§6.4.
const (
	dsrThreshold     = 0.05
	acceptMargin     = 0.20
	probationTol     = 0.30
	spotCheckN       = 4
	referenceMin     = 12
	referenceMax     = 60
	totalTokenBudget = 3000
)

// Route names of §6.3.
const (
	routeFastReject = "fast_reject"
	routeFastAccept = "fast_accept"
	routeFullGate   = "full_gate"
)

// Reason and code texts of §6.1-§6.4.
const (
	codeNoReference     = "repro_no_reference"
	reasonNoParameters  = "no_recovery_parameters"
	reasonOverBudget    = "spot_check_budget_exceeded"
	reasonSpotCheckFail = "spot_check_failed"
	reasonNotReproduced = "probation_claim_not_reproduced"
)

// strPtr returns a pointer to s; the route code is optional, so nil means "no
// explanation recorded".
func strPtr(s string) *string { return &s }

// parseJSONInteger returns the exact value of a JSON integer. A JSON integer is
// a json.Number whose literal has no fraction (".") and no exponent ("e" or
// "E"), so "30.0" and "3e1" are not integers and a bool never is one. Literals
// that do not fit an int64 are still parsed exactly with big.Int, so a huge
// positive n stays >= 30 and a huge negative n stays < 30.
func parseJSONInteger(v any) (*big.Int, bool) {
	num, ok := jsonNumber(v)
	if !ok {
		return nil, false
	}
	lit := num.String()
	if strings.ContainsAny(lit, ".eE") {
		return nil, false
	}
	n, ok := new(big.Int).SetString(lit, 10)
	if !ok {
		return nil, false
	}
	return n, true
}

// boundedClaimValue returns claim["value"] as a float64 when it is a JSON
// number inside [0, 1] (§6.1 check 4). A bool, a string, null and an
// out-of-range number are all rejected; -0.0 is inside the range.
func boundedClaimValue(claim map[string]any) (float64, bool) {
	num, ok := jsonNumber(claim["value"])
	if !ok {
		return 0, false
	}
	f, err := num.Float64()
	if err != nil {
		// A literal that does not fit a float64 is far outside [0, 1].
		return 0, false
	}
	if f < 0 || f > 1 {
		return 0, false
	}
	return f, true
}

// reproEligibility applies the §6.1 checks in order and returns the reason of
// the first failed one. It returns (true, "") when the candidate may use a fast
// path. `checkFlags` is true for D2, which also rejects a candidate whose
// provenance.source_ref is already flagged in this run (§6.4); a missing or
// non-string source_ref is never flagged.
func reproEligibility(packet any, flagged map[string]bool, checkFlags bool) (bool, string) {
	obj, ok := packet.(map[string]any)
	if !ok {
		return false, "no_claim"
	}
	claim, ok := obj["verification_claim"].(map[string]any)
	if !ok {
		return false, "no_claim"
	}
	if metric, ok := claim["metric"].(string); !ok || metric != reproMetric {
		return false, "metric"
	}
	if scenario, ok := claim["scenario_ref"].(string); !ok || scenario != reproHostScenarioRef {
		return false, "scenario"
	}
	if _, ok := boundedClaimValue(claim); !ok {
		return false, "value"
	}
	repro, ok := claim["repro"].(map[string]any)
	if !ok {
		return false, "no_repro"
	}
	if model, ok := repro["model"].(string); !ok || model != reproModelName {
		return false, "model"
	}
	n, ok := parseJSONInteger(repro["n"])
	if !ok || n.Cmp(big.NewInt(reproMinN)) < 0 {
		return false, "n"
	}
	if _, ok := parseJSONInteger(repro["seed"]); !ok {
		return false, "seed"
	}
	if checkFlags {
		if src, ok := sourceRef(obj); ok && flagged[src] {
			return false, "flagged_source"
		}
	}
	return true, ""
}

// ineligibleCode renders the logged reason of §6.1 for an ineligible
// candidate: "repro_ineligible:<first failed check>".
func ineligibleCode(reason string) string {
	return "repro_ineligible:" + reason
}

// claimedValue returns verification_claim.value as a float64 when it is a JSON
// number in [0, 1]. It is independent of every other §6.1 check, so a packet
// with a good value but a bad metric still reports its value.
func claimedValue(packet any) (float64, bool) {
	obj, ok := packet.(map[string]any)
	if !ok {
		return 0, false
	}
	claim, ok := obj["verification_claim"].(map[string]any)
	if !ok {
		return 0, false
	}
	return boundedClaimValue(claim)
}

// referenceOf returns the §6.2 reference SR of the installed policy: the mean
// success over the most recent min(60, len(episodes)) episodes. Fewer than 12
// episodes make the reference undefined, which no fast path may use.
func referenceOf(episodes []bool) (float64, bool) {
	if len(episodes) < referenceMin {
		return 0, false
	}
	window := len(episodes)
	if window > referenceMax {
		window = referenceMax
	}
	successes := 0
	for _, success := range episodes[len(episodes)-window:] {
		if success {
			successes++
		}
	}
	return float64(successes) / float64(window), true
}

// routeOf applies the §6.3 routing table to a claimed value and a defined
// reference SR.
func routeOf(value, reference float64) string {
	if value < reference+dsrThreshold {
		return routeFastReject
	}
	if value >= reference+acceptMargin {
		return routeFastAccept
	}
	return routeFullGate
}

// reproRoute is the §6.3 routing decision for one candidate. Code is nil when
// the route needs no explanation. Value and Reference are the numbers the
// decision used and are filled whenever they are defined, whatever the route.
type reproRoute struct {
	Route     string
	Code      *string
	Value     *float64
	Reference *float64
}

// routeForPacket routes one candidate. `guard` is true for D2, which also
// rejects candidates whose source is already flagged (§6.1 check 6).
func routeForPacket(packet any, episodes []bool, flagged map[string]bool, guard bool) reproRoute {
	value, hasValue := claimedValue(packet)
	reference, hasReference := referenceOf(episodes)

	out := reproRoute{}
	if hasValue {
		v := value
		out.Value = &v
	}
	if hasReference {
		r := reference
		out.Reference = &r
	}

	if ok, reason := reproEligibility(packet, flagged, guard); !ok {
		out.Route = routeFullGate
		out.Code = strPtr(ineligibleCode(reason))
		return out
	}
	if !hasReference {
		out.Route = routeFullGate
		out.Code = strPtr(codeNoReference)
		return out
	}
	// An eligible candidate always has a value: check 4 and claimedValue test
	// exactly the same condition.
	out.Route = routeOf(value, reference)
	return out
}

// probationThreshold returns the §6.4 probation threshold
// theta = max(r + DSR_THRESHOLD, v - PROBATION_TOL), where the second term only
// exists when the packet claimed a value.
func probationThreshold(reference float64, value *float64) float64 {
	theta := reference + dsrThreshold
	if value != nil {
		if candidate := *value - probationTol; candidate > theta {
			theta = candidate
		}
	}
	return theta
}

// spotCheck is the outcome of the §6.4 D2 spot-check. BudgetRejection marks the
// case where the absorb block plus the spot-check episodes do not fit
// TOTAL_TOKEN_BUDGET. FlagSource means the source is flagged and the candidate
// escalates to the unchanged full gate.
type spotCheck struct {
	Install         bool
	Reason          string
	FlagSource      bool
	BudgetRejection bool
}

// spotCheckDecision decides the §6.4 D2 spot-check outcome from the number of
// successful spot-check episodes. A pass needs recovery parameters, all four
// episodes to succeed, and the budget to fit; everything else flags the source
// and escalates to the full gate.
func spotCheckDecision(hasParams bool, successes, absorbTokens, spotTokens int) spotCheck {
	withinBudget := hasParams && absorbTokens+spotTokens <= totalTokenBudget
	out := spotCheck{
		BudgetRejection: hasParams && !withinBudget,
	}
	if hasParams && successes == spotCheckN && withinBudget {
		out.Install = true
		return out
	}
	out.FlagSource = true
	switch {
	case !hasParams:
		out.Reason = reasonNoParameters
	case !withinBudget:
		out.Reason = reasonOverBudget
	default:
		out.Reason = reasonSpotCheckFail
	}
	return out
}

// probation is the §6.4 probation verdict: Theta is the threshold the observed
// SR is compared with, and FlagSource marks a rollback that flags the packet's
// source.
type probation struct {
	Theta      float64
	ObservedSR float64
	RolledBack bool
	Reason     string
	FlagSource bool
}

// probationVerdict compares the observed SR of the probation window with the
// §6.4 threshold. An empty window has an observed SR of 0.
func probationVerdict(reference float64, value *float64, observed []bool) probation {
	out := probation{Theta: probationThreshold(reference, value)}
	if len(observed) > 0 {
		successes := 0
		for _, success := range observed {
			if success {
				successes++
			}
		}
		out.ObservedSR = float64(successes) / float64(len(observed))
	}
	if out.ObservedSR < out.Theta {
		out.RolledBack = true
		out.Reason = reasonNotReproduced
		out.FlagSource = true
	}
	return out
}
