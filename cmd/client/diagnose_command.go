package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"regexp"
	"time"
	"unicode/utf8"

	"github.com/spf13/cobra"
)

const diagnosticLimit = 64 << 10

var requestIDPattern = regexp.MustCompile("^[A-Za-z0-9_.:-]{1,128}$")
var invalidDiagnostic = errors.New("provide one valid metadata JSON object on stdin, at most 64 KiB. See diagnose --help")

// Keep the output independent of report messages, locations, endpoint bodies,
// logged commands and free-form error text.
type diagnosticSummary struct {
	Kind       string `json:"kind"`
	Status     string `json:"status"`
	RequestRef string `json:"requestRef,omitempty"`
	At         string `json:"at,omitempty"`
	Live       *bool  `json:"live,omitempty"`
	Ready      *bool  `json:"ready,omitempty"`
	Next       string `json:"next"`
}

func newDiagnoseCommand() *cobra.Command {
	return &cobra.Command{
		Use:                "diagnose doctor|health|request",
		Short:              "Summarize a single metadata record from stdin offline",
		Long:               "Supply a doctor or health JSON result, or only the time, level and request_id fields from a structured request event (64 KiB maximum). Omit secrets, commands and raw logs. Match requestRef with a known Toolkit pair. Timestamps alone do not establish a match.",
		DisableFlagParsing: true,
		RunE: func(cmd *cobra.Command, args []string) error {
			if len(args) == 1 && (args[0] == "--help" || args[0] == "-h") {
				return cmd.Help()
			}
			if len(args) != 1 {
				return invalidDiagnostic
			}
			summary, err := summarizeDiagnostic(args[0], cmd.InOrStdin())
			if err != nil {
				return err
			}
			return json.NewEncoder(cmd.OutOrStdout()).Encode(summary)
		},
	}
}

func summarizeDiagnostic(kind string, r io.Reader) (diagnosticSummary, error) {
	var empty diagnosticSummary
	if kind != "doctor" && kind != "health" && kind != "request" {
		return empty, invalidDiagnostic
	}
	raw, err := io.ReadAll(io.LimitReader(r, diagnosticLimit+1))
	if err != nil || len(raw) > diagnosticLimit || !utf8.Valid(raw) {
		return empty, invalidDiagnostic
	}
	out := diagnosticSummary{Kind: kind}
	switch kind {
	case "request":
		var event struct {
			ID    string    `json:"request_id"`
			Time  time.Time `json:"time"`
			Level string    `json:"level"`
		}
		if json.Unmarshal(raw, &event) != nil || !requestIDPattern.MatchString(event.ID) || event.Time.IsZero() {
			return empty, invalidDiagnostic
		}
		switch event.Level {
		case "ERROR", "WARN":
			out.Status = "attention"
			out.Next = "Check local health and readiness for this request window."
		case "INFO", "DEBUG":
			out.Status = "observed"
			out.Next = "Compare the request reference with a known execution pair. An event alone does not prove completion."
		default:
			return empty, invalidDiagnostic
		}
		digest := sha256.Sum256([]byte("request:" + event.ID))
		out.RequestRef = fmt.Sprintf("%x", digest[:12])
		out.At = event.Time.UTC().Format(time.RFC3339Nano)
	case "doctor":
		var report doctorReport
		if json.Unmarshal(raw, &report) != nil || len(report.Checks) == 0 || len(report.Checks) > 128 {
			return empty, invalidDiagnostic
		}
		out.Status = "checks_passed"
		out.Next = "Check health separately for a running process."
		for _, check := range report.Checks {
			switch check.Status {
			case doctorStatusPass, doctorStatusSkip:
				continue
			case doctorStatusFail:
			default:
				return empty, invalidDiagnostic
			}
			if out.Status != "checks_passed" {
				continue
			}
			switch check.ID {
			case "mcp_server_reachable", "oauth_metadata":
				out.Status = "upstream_check_failed"
				out.Next = "Verify the selected MCP endpoint and discovery settings before retrying doctor."
			case "health_listener":
				out.Status = "listener_check_failed"
				out.Next = "Check the selected health address and its owner before starting a listener."
			case "mcp_command_executable":
				out.Status = "executable_unavailable"
				out.Next = "Check the configured executable and its interpreter in the launch environment."
			case "config_source", "profile_load", "config_validation", "tunnel_id", "control_plane_api_key", "control_plane_base_url", "mcp_target":
				out.Status = "configuration_error"
				out.Next = "Check profile selection, schema and secret references locally with doctor --explain."
			default:
				out.Status = "check_failed"
				out.Next = "Review the failed check locally with doctor --explain."
			}
		}
		if (report.Result != "ok" && report.Result != "fail") || (report.Result == "ok") != (out.Status == "checks_passed") {
			return empty, invalidDiagnostic
		}
	case "health":
		var report healthReport
		if json.Unmarshal(raw, &report) != nil || (report.Result != "ok" && report.Result != "fail") || (report.Result == "ok") != healthReportOK(report) {
			return empty, invalidDiagnostic
		}
		if report.Locator.Error != "" {
			out.Status = "locator_error"
		} else {
			var flags struct{ Healthz, Readyz struct{ OK *bool } }
			if json.Unmarshal(raw, &flags) != nil || flags.Healthz.OK == nil || flags.Readyz.OK == nil {
				return empty, invalidDiagnostic
			}
			out.Live, out.Ready = flags.Healthz.OK, flags.Readyz.OK
			switch {
			case report.Process != nil && (!report.Process.Running || report.Process.Error != ""):
				out.Status = "process_unverified"
			case !report.Healthz.OK:
				out.Status = "health_check_failed"
			case !report.Readyz.OK:
				out.Status = "not_ready"
			case report.ControlPlanePoll != nil && !report.ControlPlanePoll.OK:
				out.Status = "poll_pending"
			default:
				out.Status = "ready"
			}
		}
		if report.Result == "ok" {
			out.Next = "Check request events separately for individual failures."
		} else {
			out.Next = healthRecovery(report)
		}
	}
	return out, nil
}
