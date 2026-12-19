package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
	"time"
)

const validClientBody = `203.0.113.7|["中国","四川","成都","","联通"]|2|联通|45902`

func useControlServers(t *testing.T, servers ...string) {
	t.Helper()
	old := ctrlServers
	ctrlServers = servers
	t.Cleanup(func() { ctrlServers = old })
}

func TestControlServers(t *testing.T) {
	want := []string{
		"https://down.cnspeedtest.cn:8043",
		"https://dlcv2.cnspeedtest.cn:8443",
		"http://dlc.duoweisoft.com:8096",
		"http://dlcv2.duoweisoft.com:8088",
	}
	if !reflect.DeepEqual(ctrlServers, want) {
		t.Fatalf("control servers = %v, want %v", ctrlServers, want)
	}
}

func TestParseClientInfo(t *testing.T) {
	tests := []struct {
		name string
		body string
		want ClientInfo
	}{
		{"IPv4", validClientBody, ClientInfo{"203.0.113.7", "四川", "成都", "联通"}},
		{"IPv6", `2001:db8::1|["中国","四川","成都","","联通"]`, ClientInfo{"2001:db8::1", "四川", "成都", "联通"}},
		{"whitespace", " \n203.0.113.7 |[\"中国\",\" 四川 \",\" 成都 \",\"\",\" 联通 \"]\r\n", ClientInfo{"203.0.113.7", "四川", "成都", "联通"}},
		{"operator fallback", `203.0.113.7|["中国","四川","成都"]|2|联通`, ClientInfo{"203.0.113.7", "四川", "成都", "联通"}},
		{"empty city", `203.0.113.7|["中国","四川","","","联通"]`, ClientInfo{"203.0.113.7", "四川", "", "联通"}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got, err := parseClientInfo(tt.body)
			if err != nil || got != tt.want {
				t.Fatalf("parseClientInfo() = %+v, %v; want %+v", got, err, tt.want)
			}
		})
	}
}

func TestParseClientInfoRejectsInvalidResponses(t *testing.T) {
	for name, body := range map[string]string{
		"empty":            "",
		"HTML":             "<html>maintenance</html>",
		"invalid IP":       `not-an-IP|["中国","四川","成都","","联通"]`,
		"IP only":          "203.0.113.7",
		"malformed JSON":   `203.0.113.7|[`,
		"wrong JSON types": `203.0.113.7|[1,2,3]`,
		"short location":   `203.0.113.7|["中国"]|2|联通`,
		"empty province":   `203.0.113.7|["中国","","成都","","联通"]`,
		"missing operator": `203.0.113.7|["中国","四川","成都"]`,
		"empty operator":   `203.0.113.7|["中国","四川","成都","",""]|2|`,
	} {
		t.Run(name, func(t *testing.T) {
			info, err := parseClientInfo(body)
			if err == nil || info != (ClientInfo{}) {
				t.Fatalf("invalid response accepted: %+v, %v", info, err)
			}
		})
	}
}

func TestFetchClientPrefersFirstValidServer(t *testing.T) {
	first := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/dataServer/getIpLocSP.php" || r.UserAgent() != uaDalvik {
			t.Errorf("unexpected request: %s, %q", r.URL.Path, r.UserAgent())
		}
		_, _ = w.Write([]byte(validClientBody))
	}))
	defer first.Close()
	secondCalls := 0
	second := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		secondCalls++
		_, _ = w.Write([]byte(validClientBody))
	}))
	defer second.Close()
	useControlServers(t, first.URL, second.URL)
	base, info, err := fetchClient()
	if err != nil || base != first.URL || info.IP != "203.0.113.7" || secondCalls != 0 {
		t.Fatalf("fetchClient() = %q, %+v, %v; second calls = %d", base, info, err, secondCalls)
	}
}

func TestFetchClientFallsBack(t *testing.T) {
	for _, tt := range []struct {
		name   string
		status int
		body   string
	}{
		{"HTTP failure", http.StatusServiceUnavailable, validClientBody},
		{"HTML with HTTP 200", http.StatusOK, "<html>maintenance</html>"},
		{"invalid location", http.StatusOK, `203.0.113.8|["中国"]|2|移动`},
		{"oversized response", http.StatusOK, strings.Repeat("x", (1<<20)+1)},
	} {
		t.Run(tt.name, func(t *testing.T) {
			bad := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.WriteHeader(tt.status)
				_, _ = w.Write([]byte(tt.body))
			}))
			defer bad.Close()
			good := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				_, _ = w.Write([]byte(validClientBody))
			}))
			defer good.Close()
			useControlServers(t, bad.URL, good.URL)
			base, info, err := fetchClient()
			if err != nil || base != good.URL || info != (ClientInfo{"203.0.113.7", "四川", "成都", "联通"}) {
				t.Fatalf("fallback = %q, %+v, %v", base, info, err)
			}
		})
	}
}

func TestFetchClientFallsBackAfterConnectionFailure(t *testing.T) {
	closed := httptest.NewServer(http.NotFoundHandler())
	closed.Close()
	good := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(validClientBody))
	}))
	defer good.Close()
	useControlServers(t, closed.URL, good.URL)
	base, _, err := fetchClient()
	if err != nil || base != good.URL {
		t.Fatalf("connection fallback = %q, %v", base, err)
	}
}

func TestFetchClientReportsAllFailures(t *testing.T) {
	badStatus := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusBadGateway)
		_, _ = w.Write([]byte("secret response marker"))
	}))
	defer badStatus.Close()
	badBody := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte("secret response marker"))
	}))
	defer badBody.Close()
	useControlServers(t, badStatus.URL, badBody.URL)
	base, info, err := fetchClient()
	if err == nil || base != "" || info != (ClientInfo{}) {
		t.Fatalf("failure result = %q, %+v, %v", base, info, err)
	}
	for _, text := range []string{badStatus.URL, badBody.URL, "HTTP 502", "有效出口 IP"} {
		if !strings.Contains(err.Error(), text) {
			t.Errorf("error %q does not contain %q", err, text)
		}
	}
	if strings.Contains(err.Error(), "secret response marker") {
		t.Fatal("error leaked response body")
	}
}

func TestFetchClientWithoutServers(t *testing.T) {
	useControlServers(t)
	_, _, err := fetchClient()
	if err == nil {
		t.Fatal("missing control servers accepted")
	}
}

func TestHTTPGetTimeout(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		<-r.Context().Done()
	}))
	defer server.Close()
	_, err := httpGet(server.URL, 30*time.Millisecond)
	if err == nil {
		t.Fatal("request did not time out")
	}
}

func TestHTTPGetBodyLimit(t *testing.T) {
	for _, size := range []int{1 << 20, (1 << 20) + 1} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			_, _ = w.Write([]byte(strings.Repeat("x", size)))
		}))
		body, err := httpGet(server.URL, time.Second)
		server.Close()
		if size == 1<<20 && (err != nil || len(body) != size) {
			t.Fatalf("exact limit rejected: length %d, %v", len(body), err)
		}
		if size > 1<<20 && err == nil {
			t.Fatal("oversized response accepted")
		}
	}
}

func TestMatchServersUsesSelectedBase(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/dataServer/mobilematch_many.php" || r.UserAgent() != uaDalvik {
			t.Errorf("unexpected request: %s, %q", r.URL.Path, r.UserAgent())
		}
		q := r.URL.Query()
		for key, want := range map[string]string{"ip": "203.0.113.7", "province": "四川", "city": "成都", "wifioper": "联通", "ipv6": "0", "pkg": pkgName, "model": "Android"} {
			if q.Get(key) != want {
				t.Errorf("query %s = %q, want %q", key, q.Get(key), want)
			}
		}
		_ = json.NewEncoder(w).Encode([]map[string]any{{"hostid": "1802", "hostname": "测试节点", "hostip": "192.0.2.1", "port": "65499", "pname": "四川", "city": "成都"}})
	}))
	defer server.Close()
	servers, err := matchServers(server.URL, "203.0.113.7", "四川", "成都", "联通", false)
	if err != nil || len(servers) != 1 || servers[0].HostIP != "192.0.2.1" || servers[0].Port != 65499 {
		t.Fatalf("matchServers() = %+v, %v", servers, err)
	}
}

func TestMatchServersRejectsHTTPError(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusBadGateway)
		_, _ = w.Write([]byte(`[]`))
	}))
	defer server.Close()
	_, err := matchServers(server.URL, "203.0.113.7", "四川", "成都", "联通", false)
	if err == nil || !strings.Contains(err.Error(), "HTTP 502") {
		t.Fatalf("HTTP failure accepted: %v", err)
	}
}
