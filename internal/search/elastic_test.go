package search

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"sync"
	"testing"
)

func TestVersionAwareDuplicateAndOutOfOrder(t *testing.T) {
	var mu sync.Mutex
	var stored int64
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		if r.URL.Query().Get("version_type") != "external" || r.URL.Path != "/products/_doc/1" {
			t.Error("missing external version or product ID")
		}
		version, err := strconv.ParseInt(r.URL.Query().Get("version"), 10, 64)
		if err != nil {
			t.Error(err)
		}
		if version <= stored {
			w.WriteHeader(409)
			fmt.Fprint(w, `{"error":{"type":"version_conflict_engine_exception"}}`)
			return
		}
		stored = version
		w.WriteHeader(201)
	}))
	defer server.Close()
	e, err := Open(server.URL, "products")
	if err != nil {
		t.Fatal(err)
	}
	for _, version := range []int64{2, 2, 1, 3} {
		if err := e.Index(context.Background(), 1, version, json.RawMessage(`{"id":1}`)); err != nil {
			t.Fatal(err)
		}
	}
	mu.Lock()
	defer mu.Unlock()
	if stored != 3 {
		t.Fatalf("last stored version = %d", stored)
	}
}
