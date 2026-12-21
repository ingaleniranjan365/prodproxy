// events-api: page-view events kept in ClickHouse, read and written through clickhouse-go's native pool.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/ClickHouse/clickhouse-go/v2"
	"github.com/ClickHouse/clickhouse-go/v2/lib/driver"
)

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

var conn driver.Conn

// do runs one statement with a short per-attempt deadline and tries again on a connection that turns out dead or
// silent (the managed proxy drains connections without closing them during scaling).
func do(ctx context.Context, fn func(context.Context) error) error {
	var err error
	for attempt := 0; attempt < 8; attempt++ {
		c, cancel := context.WithTimeout(ctx, 700*time.Millisecond)
		err = fn(c)
		cancel()
		if err == nil || ctx.Err() != nil || !retryable(err) {
			return err
		}
	}
	return err
}

func retryable(err error) bool {
	if errors.Is(err, io.EOF) || errors.Is(err, context.DeadlineExceeded) || errors.Is(err, syscall.ECONNRESET) || errors.Is(err, syscall.EPIPE) {
		return true
	}
	var ne net.Error
	if errors.As(err, &ne) {
		return true
	}
	s := err.Error()
	return strings.Contains(s, "EOF") || strings.Contains(s, "reset") || strings.Contains(s, "broken pipe") || strings.Contains(s, "timeout")
}

func send(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(body)
}

func main() {
	var err error
	conn, err = clickhouse.Open(&clickhouse.Options{
		Addr:        []string{env("CH_HOST", "127.0.0.1") + ":" + env("CH_PORT", "9000")},
		Auth:        clickhouse.Auth{Database: env("CH_DATABASE", "events"), Username: "default"},
		DialTimeout: time.Second,
	})
	if err != nil {
		log.Fatalf("ERROR open clickhouse: %v", err)
	}
	http.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("ok")) })
	// GET /sites/{id}/views: page views for a site over the last day. POST /sites/{id}/views: record one.
	http.HandleFunc("/sites/", func(w http.ResponseWriter, r *http.Request) {
		parts := strings.Split(strings.Trim(r.URL.Path, "/"), "/")
		if len(parts) != 3 || parts[2] != "views" {
			http.NotFound(w, r)
			return
		}
		site, err := strconv.Atoi(parts[1])
		if err != nil {
			http.NotFound(w, r)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
		defer cancel()
		switch r.Method {
		case http.MethodGet:
			var n uint64
			err = do(ctx, func(c context.Context) error {
				return conn.QueryRow(c, "SELECT count() FROM page_views WHERE site_id = ? AND ts > now() - INTERVAL 1 DAY", site).Scan(&n)
			})
			if err == nil {
				send(w, 200, map[string]any{"site": site, "views": n})
				return
			}
		case http.MethodPost:
			err = do(ctx, func(c context.Context) error {
				return conn.Exec(c, "INSERT INTO page_views (site_id, ts) VALUES (?, now())", site)
			})
			if err == nil {
				send(w, 200, map[string]any{"site": site, "recorded": true})
				return
			}
		default:
			w.WriteHeader(405)
			return
		}
		log.Printf("ERROR %s /sites/:id/views failed: %v", r.Method, err)
		send(w, 500, map[string]any{"error": err.Error()})
	})
	port := env("PORT", "8074")
	log.Printf("INFO events API on %s", port)
	log.Fatal(http.ListenAndServe("127.0.0.1:"+port, nil))
}
