package mcpclient

import (
	"bytes"
	"encoding/json"
	"log/slog"
	"regexp"
)

var executionLogID = regexp.MustCompile("^[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}$")

func validLoggingCapability(raw json.RawMessage) bool {
	raw = bytes.TrimSpace(raw)
	return len(raw) > 0 && raw[0] == '{' && json.Valid(raw)
}

type localExecutionLog struct {
	Event       string
	ExecutionID string
	Status      string
	Background  *bool
	Timestamp   *int64
	ExitCode    *int64
}

func parseLocalExecutionLog(raw json.RawMessage) (localExecutionLog, bool) {
	var e localExecutionLog
	if len(raw) > 16*1024 {
		return e, false
	}
	var p struct {
		Level  string
		Logger string
		Data   localExecutionLog
	}
	if json.Unmarshal(raw, &p) != nil {
		return e, false
	}
	e = p.Data
	if p.Logger != "execution" || e.Event != "execution.statusChanged" || !executionLogID.MatchString(e.ExecutionID) || e.Background == nil || e.Timestamp == nil || *e.Timestamp < 0 || *e.Timestamp > 9007199254740991 {
		return e, false
	}
	switch e.Status {
	case "starting", "running", "cancelling", "completed", "cancelled":
		if p.Level != "info" {
			return e, false
		}
	case "failed":
		if p.Level != "error" {
			return e, false
		}
	default:
		return e, false
	}
	if e.ExitCode != nil && (*e.ExitCode > 9007199254740991 || *e.ExitCode < -9007199254740991) {
		return e, false
	}
	return e, true
}

func (r *serializedPersistentReader) logExecution(raw json.RawMessage) {
	e, ok := parseLocalExecutionLog(raw)
	if !ok {
		return
	}
	c, ok := r.Connection.(*stdioGenerationConnection)
	if !ok || c.owner == nil {
		return
	}
	t := c.owner
	t.mu.Lock()
	defer t.mu.Unlock()
	if !t.active || t.stopping || t.generation != c.generation || t.logger == nil {
		return
	}
	level := slog.LevelInfo
	if e.Status == "failed" {
		level = slog.LevelError
	}
	attrs := []any{"event", e.Event, "executionId", e.ExecutionID, "status", e.Status, "background", *e.Background, "timestamp", *e.Timestamp, "generation", c.generation}
	if e.ExitCode != nil {
		attrs = append(attrs, "exitCode", *e.ExitCode)
	}
	t.lifecycleLog.enqueue(t.logger, level, "MCP execution lifecycle", attrs...)
}
