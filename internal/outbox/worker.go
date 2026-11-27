package outbox

import (
	"context"
	"encoding/json"
	"log/slog"
	"math/rand/v2"
	"strconv"
	"strings"
	"sync"
	"time"

	"product-catalog/internal/observability"
)

type Event struct {
	ID, ProductID, Version, Attempts int64
	Token                            string
	Payload                          json.RawMessage
}

type Queue interface {
	Claim(context.Context, int, time.Duration) ([]Event, error)
	Ack(context.Context, Event) error
	Retry(context.Context, Event, time.Duration, string) error
}

type Sink interface {
	Index(context.Context, int64, int64, json.RawMessage) error
}

type Worker struct {
	Queue       Queue
	Sink        Sink
	Logger      *slog.Logger
	Metrics     *observability.Metrics
	Concurrency int
}

func (w Worker) Run(ctx context.Context) {
	var group sync.WaitGroup
	for range w.Concurrency {
		group.Go(func() {
			for ctx.Err() == nil {
				events, err := w.Queue.Claim(ctx, 4, 30*time.Second)
				switch {
				case err != nil:
					if ctx.Err() == nil {
						w.Logger.Warn("claim failed", "error", err)
					}
				case len(events) > 0:
					for _, event := range events {
						if ctx.Err() != nil {
							return
						}
						w.process(ctx, event)
					}
					continue
				}
				timer := time.NewTimer(150*time.Millisecond + rand.N(150*time.Millisecond))
				select {
				case <-ctx.Done():
					timer.Stop()
					return
				case <-timer.C:
				}
			}
		})
	}
	group.Wait()
}

func (w Worker) process(ctx context.Context, e Event) {
	start := time.Now()
	defer func() { w.Metrics.Delivery.Observe(time.Since(start).Seconds()) }()
	index, cancel := context.WithTimeout(ctx, 4*time.Second)
	err := w.Sink.Index(index, e.ProductID, e.Version, e.Payload)
	cancel()
	if ctx.Err() != nil {
		return
	}
	if err == nil {
		err = w.Queue.Ack(ctx, e)
	} else {
		w.Metrics.Retries.Inc()
		delay := time.Second << min(e.Attempts-1, 8)
		message := strconv.QuoteToASCII(err.Error())
		if len(message) > 350 {
			message = message[:350]
		}
		w.Logger.Warn("index attempt failed", "event_id", e.ID, "attempt", e.Attempts, "error", message)
		err = w.Queue.Retry(ctx, e, delay+rand.N(delay/2), strings.ReplaceAll(message, "\x00", ""))
	}
	if err != nil {
		w.Logger.Warn("outbox completion failed", "event_id", e.ID, "error", err)
	}
}
