package main

import (
	"bufio"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// The proxy forwards to the phone listener and lets live events (SSE) through at once.
func TestProxyForwardsAndStreams(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer key" {
			http.Error(w, "no", http.StatusUnauthorized)
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		w.Write([]byte("data: first\n\n"))
		w.(http.Flusher).Flush()
		time.Sleep(3 * time.Second) // the first event must arrive before the stream ends
		w.Write([]byte("data: second\n\n"))
	}))
	defer backend.Close()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	go serve(ln, newProxy(strings.TrimPrefix(backend.URL, "http://")))
	base := "http://" + ln.Addr().String()

	if r, _ := http.Get(base + "/api/events"); r.StatusCode != http.StatusUnauthorized {
		t.Fatalf("no key: %d", r.StatusCode)
	}
	req, _ := http.NewRequest("GET", base+"/api/events", nil)
	req.Header.Set("Authorization", "Bearer key")
	t0 := time.Now()
	r, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	line, _ := bufio.NewReader(r.Body).ReadString('\n')
	if line != "data: first\n" || time.Since(t0) > 2*time.Second {
		t.Fatalf("first event %q after %v", line, time.Since(t0))
	}
}

func TestProxyTargetDown(t *testing.T) {
	ln, _ := net.Listen("tcp", "127.0.0.1:0")
	go serve(ln, newProxy("127.0.0.1:1"))
	r, err := http.Get("http://" + ln.Addr().String() + "/")
	if err != nil || r.StatusCode != http.StatusBadGateway {
		t.Fatalf("%v %v", r, err)
	}
}
