package main

// Local cross-language fixture only. Control frames are trusted test setup,
// never accepted by the production notification receiver.
import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"

	"github.com/openai/tunnel-client/pkg/mcpclient"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
func run() error {
	r, err := mcpclient.NewExecutionReceiver(9)
	if err != nil {
		return err
	}
	scan := bufio.NewScanner(os.Stdin)
	scan.Buffer(make([]byte, 4096), 4096)
	counts := map[string]int{}
	chats := map[string]int{}
	for scan.Scan() {
		var f struct {
			Bind         string          `json:"fixtureBind"`
			Conversation string          `json:"conversation"`
			Method       string          `json:"method"`
			Params       json.RawMessage `json:"params"`
		}
		if err = json.Unmarshal(scan.Bytes(), &f); err != nil {
			return err
		}
		if f.Bind != "" {
			if err = r.Bind(9, f.Conversation, f.Bind); err != nil {
				return err
			}
			continue
		}
		if f.Method != "notifications/terminal-toolkit/execution" || !r.Receive(9, f.Params) {
			return fmt.Errorf("notification rejected")
		}
		if r.Receive(9, f.Params) || r.Receive(8, f.Params) {
			return fmt.Errorf("duplicate or stale event accepted")
		}
		n, ok := r.Pop()
		if !ok {
			return fmt.Errorf("missing notice")
		}
		counts[n.Status]++
		chats[n.Conversation]++
	}
	if err = scan.Err(); err != nil {
		return err
	}
	if counts["completed"] != 1 || counts["failed"] != 1 || counts["cancelled"] != 1 || chats["chat-a"] != 2 || chats["chat-b"] != 1 {
		return fmt.Errorf("unexpected results: %v %v", counts, chats)
	}
	r.Disconnect(9)
	fmt.Println("PASS: 3 child execution notices; completion, failure, cancellation, conversation isolation, duplicate and generation fencing")
	return nil
}
