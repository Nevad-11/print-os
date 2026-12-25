// printos-tailnet: PRINT OS on the user's private Tailscale network ("from anywhere" phone access).
//
// Started by the PRINT OS engine when the user turns it on (Settings › General › Phone). It joins the user's
// tailnet as its own device (tsnet: userspace networking, no driver, no administrator rights, nothing
// installed on the computer) and forwards what reaches it to the engine's phone listener on this computer,
// which still asks for the phone access key. Only the user's own devices, signed in to the same Tailscale
// account, can reach it: no public address (no Funnel).
//
// Protocol with the engine (one JSON object per line):
//   - stdout: the state each time it changes: {"state": "NeedsLogin", "auth_url": "...", ...}
//   - stdin: "logout" signs this device out of Tailscale then exits; end of input (engine gone) exits.
//
// Built with the ts_omit_logtail tag: no logs are uploaded to Tailscale.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"

	"tailscale.com/client/local"
	"tailscale.com/tsnet"
)

type state struct {
	State    string   `json:"state"`              // Starting, NeedsLogin, NeedsMachineAuth, Running, Stopped, Error
	AuthURL  string   `json:"auth_url,omitempty"` // sign-in page while NeedsLogin
	DNSName  string   `json:"dns_name,omitempty"` // e.g. printos.tail1234.ts.net
	IPs      []string `json:"ips,omitempty"`
	Tailnet  string   `json:"tailnet,omitempty"`
	MagicDNS bool     `json:"magic_dns"`
	HTTPS    bool     `json:"https"` // HTTPS certificates are enabled for the tailnet and served here
	URL      string   `json:"url,omitempty"`
	// when this device must sign in again (Unix seconds); 0 = never (key expiry disabled in the console)
	KeyExpiry int64  `json:"key_expiry,omitempty"`
	Error     string `json:"error,omitempty"`
}

var (
	outMu sync.Mutex
	last  string
)

func emit(s state) {
	b, _ := json.Marshal(s)
	outMu.Lock()
	defer outMu.Unlock()
	if string(b) == last {
		return
	}
	last = string(b)
	fmt.Println(string(b))
}

func main() {
	dir := flag.String("dir", "", "state directory (the device's Tailscale identity)")
	hostname := flag.String("hostname", "printos", "device name in the tailnet")
	target := flag.String("target", "127.0.0.1:8770", "PRINT OS phone listener to forward to")
	flag.Parse()
	log.SetOutput(os.Stderr)
	if *dir == "" {
		emit(state{State: "Error", Error: "missing -dir"})
		os.Exit(2)
	}

	srv := &tsnet.Server{Dir: *dir, Hostname: *hostname, UserLogf: func(string, ...any) {}}
	emit(state{State: "Starting"})
	if err := srv.Start(); err != nil {
		emit(state{State: "Error", Error: err.Error()})
		os.Exit(1)
	}
	defer srv.Close()
	lc, err := srv.LocalClient()
	if err != nil {
		emit(state{State: "Error", Error: err.Error()})
		os.Exit(1)
	}

	done := make(chan struct{})
	go readCommands(lc, done)

	proxy := newProxy(*target)
	var httpOn, httpsOn bool
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	for {
		s := status(lc)
		if s.State == "Running" {
			if !httpOn { // plain HTTP inside the tailnet (WireGuard already encrypts it)
				if ln, err := srv.Listen("tcp", ":80"); err == nil {
					httpOn = true
					go serve(ln, proxy)
				} else {
					s.Error = err.Error()
				}
			}
			if s.HTTPS && !httpsOn { // HTTPS once certificates are enabled (tailnet admin console › DNS)
				if ln, err := srv.ListenTLS("tcp", ":443"); err == nil {
					httpsOn = true
					go serve(ln, proxy)
				} else {
					s.Error = err.Error()
				}
			}
			s.HTTPS = httpsOn
			host := s.DNSName
			if !s.MagicDNS || host == "" {
				host = first(s.IPs)
			}
			if httpsOn {
				s.URL = "https://" + s.DNSName + "/"
			} else if host != "" {
				s.URL = "http://" + host + "/"
			}
		}
		emit(s)
		select {
		case <-done:
			return
		case <-tick.C:
		}
	}
}

func status(lc *local.Client) state {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	st, err := lc.StatusWithoutPeers(ctx)
	if err != nil {
		return state{State: "Error", Error: err.Error()}
	}
	s := state{State: st.BackendState, AuthURL: st.AuthURL, HTTPS: len(st.CertDomains) > 0}
	if st.Self != nil {
		s.DNSName = strings.TrimSuffix(st.Self.DNSName, ".")
		if st.Self.KeyExpiry != nil && !st.Self.KeyExpiry.IsZero() {
			s.KeyExpiry = st.Self.KeyExpiry.Unix()
		}
	}
	for _, ip := range st.TailscaleIPs {
		s.IPs = append(s.IPs, ip.String())
	}
	if st.CurrentTailnet != nil {
		s.Tailnet = st.CurrentTailnet.Name
		s.MagicDNS = st.CurrentTailnet.MagicDNSEnabled
	}
	s.HTTPS = s.HTTPS && s.MagicDNS
	return s
}

func readCommands(lc *local.Client, done chan struct{}) {
	defer close(done)
	buf := make([]byte, 256)
	var line strings.Builder
	for {
		n, err := os.Stdin.Read(buf)
		line.Write(buf[:n])
		for {
			s := line.String()
			i := strings.IndexByte(s, '\n')
			if i < 0 {
				break
			}
			cmd := strings.TrimSpace(s[:i])
			line.Reset()
			line.WriteString(s[i+1:])
			if cmd == "logout" {
				ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
				if err := lc.Logout(ctx); err != nil {
					emit(state{State: "Error", Error: "logout: " + err.Error()})
				} else {
					emit(state{State: "LoggedOut"})
				}
				cancel()
				return
			}
		}
		if err != nil { // engine gone (or closed our input): stop
			return
		}
	}
}

func newProxy(target string) *httputil.ReverseProxy {
	u := &url.URL{Scheme: "http", Host: target}
	p := httputil.NewSingleHostReverseProxy(u)
	p.FlushInterval = -1 // live events (SSE) and camera streams go through at once
	p.ErrorHandler = func(w http.ResponseWriter, _ *http.Request, err error) {
		http.Error(w, "PRINT OS is not reachable on this computer", http.StatusBadGateway)
	}
	return p
}

func serve(ln net.Listener, h http.Handler) {
	s := &http.Server{Handler: h, ReadHeaderTimeout: 20 * time.Second}
	if err := s.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Printf("serve: %v", err)
	}
}

func first(a []string) string {
	if len(a) > 0 {
		return a[0]
	}
	return ""
}
