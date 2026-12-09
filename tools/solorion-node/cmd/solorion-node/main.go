// solorion-node: the Solorion Node agent (MVP).
//
//	solorion-node enroll --hub https://HOST:8801 --code XXXX-XXXXX --state DIR [--hub-dispatch HOST:8802]
//	solorion-node run    --state DIR [--transport tcp|tsnet] [--hub-dispatch HOST:8802]
//	solorion-node install|uninstall|start|stop|restart|status --state DIR   (service wrapper)
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"

	"solorion.dev/solorion-node/internal/nodeagent"
)

func main() {
	log.SetPrefix("solorion-node: ")
	if len(os.Args) < 2 {
		fmt.Fprintln(os.Stderr, "usage: solorion-node <enroll|run|install|uninstall|start|stop|restart|status>")
		os.Exit(2)
	}
	switch os.Args[1] {
	case "enroll":
		fs := flag.NewFlagSet("enroll", flag.ExitOnError)
		hubURL := fs.String("hub", "", "hub enrollment URL, e.g. https://100.66.182.7:8801")
		code := fs.String("code", "", "one-time enrollment code from `solorion-hub code`")
		state := fs.String("state", defaultState(), "node state dir")
		dispatch := fs.String("hub-dispatch", "", "hub dispatch address host:port (stored for run)")
		timeout := fs.Duration("timeout", 10*time.Minute, "approval wait timeout")
		_ = fs.Parse(os.Args[2:])
		if *hubURL == "" || *code == "" {
			fmt.Fprintln(os.Stderr, "enroll requires --hub and --code")
			os.Exit(2)
		}
		id, err := nodeagent.Enroll(*state, *hubURL, *code, *timeout)
		if err != nil {
			fatal(err)
		}
		if *dispatch != "" {
			if err := id.SetDispatch(*dispatch); err != nil {
				fatal(err)
			}
		}
		fmt.Println("enrolled:", id.DeviceID)
	case "run":
		fs := flag.NewFlagSet("run", flag.ExitOnError)
		state := fs.String("state", defaultState(), "node state dir")
		transport := fs.String("transport", "tcp", "tcp | tsnet")
		dispatch := fs.String("hub-dispatch", "", "override hub dispatch address host:port")
		_ = fs.Parse(os.Args[2:])
		id, err := nodeagent.Load(*state)
		if err != nil {
			fatal(err)
		}
		if *dispatch != "" {
			id.HubDispatch = *dispatch
		}
		ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
		defer stop()
		if err := nodeagent.NewAgent(id, *transport).Run(ctx); err != nil {
			fatal(err)
		}
	case "install", "uninstall", "start", "stop", "restart", "status":
		fs := flag.NewFlagSet(os.Args[1], flag.ExitOnError)
		state := fs.String("state", defaultState(), "node state dir")
		transport := fs.String("transport", "tcp", "tcp | tsnet")
		_ = fs.Parse(os.Args[2:])
		id, err := nodeagent.Load(*state)
		if err != nil {
			fatal(err)
		}
		if err := nodeagent.Control(nodeagent.NewAgent(id, *transport), os.Args[1]); err != nil {
			fatal(err)
		}
		fmt.Println("service", os.Args[1], "ok")
	default:
		fmt.Fprintln(os.Stderr, "unknown command:", os.Args[1])
		os.Exit(2)
	}
}

func defaultState() string {
	home, _ := os.UserHomeDir()
	return filepath.Join(home, "solorion-node-state")
}

func fatal(err error) {
	fmt.Fprintln(os.Stderr, "error:", err)
	os.Exit(1)
}
