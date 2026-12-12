package nodeagent

import (
	"context"
	"log"

	"github.com/kardianos/service"
)

// program adapts the Agent to kardianos/service so one binary installs
// as a Windows service, systemd unit, or launchd job.
type program struct {
	agent  *Agent
	cancel context.CancelFunc
	done   chan struct{}
}

func (p *program) Start(s service.Service) error {
	ctx, cancel := context.WithCancel(context.Background())
	p.cancel = cancel
	p.done = make(chan struct{})
	go func() {
		defer close(p.done)
		if err := p.agent.Run(ctx); err != nil {
			log.Printf("solorion-node: agent exited: %v", err)
		}
	}()
	return nil
}

func (p *program) Stop(s service.Service) error {
	if p.cancel != nil {
		p.cancel()
	}
	if p.done != nil {
		<-p.done
	}
	return nil
}

// NewService builds the platform service for an agent.
func NewService(agent *Agent) (service.Service, error) {
	return service.New(&program{agent: agent}, &service.Config{
		Name:        "SolorionNode",
		DisplayName: "Solorion Node",
		Description: "Solorion fleet node agent: enrollment identity, hub dispatch connection, MCP tool surface (shell, files, screenshot).",
	})
}

// Control runs a service control verb: install, uninstall, start, stop,
// restart, status.
func Control(agent *Agent, verb string) error {
	s, err := NewService(agent)
	if err != nil {
		return err
	}
	return service.Control(s, verb)
}
