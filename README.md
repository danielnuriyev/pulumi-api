# Echo API on Kind (Pulumi)

Go echo REST API deployed to the local Kind cluster with nginx Ingress (single URL) and KEDA autoscaling based on in-flight requests per pod vs CPU cores.

## Architecture

```
Client -> echo-api.local (Ingress) -> Service -> echo-api pods
                                              ^
KEDA ScaledObject <- Prometheus <- ServiceMonitor (/metrics)
```

- **1 replica** by default; scales up when average in-flight requests per pod exceeds CPU core limit
- **podAntiAffinity** spreads replicas across nodes
- Reuses **pulumi-kind** and **opentofu-prometheus**

## Prerequisites

- [Docker](https://www.docker.com/products/docker-desktop/), [Kind](https://kind.sigs.k8s.io/), [kubectl](https://kubernetes.io/docs/tasks/tools/), [Helm](https://helm.sh/)
- [uv](https://docs.astral.sh/uv/) and [Pulumi CLI](https://www.pulumi.com/docs/install/)
- [Go](https://go.dev/) 1.23+ (to build the API image)
- Kind cluster and Prometheus stack applied:

```bash
cd ../pulumi-kind && pulumi up
cd ../opentofu-prometheus && tofu apply
```

## Kind ingress

[`pulumi-kind`](../pulumi-kind/) maps host ports 80 and 443 into the control-plane for ingress. Add the host entry:

```bash
# /etc/hosts
127.0.0.1 echo-api.local
```

Without port 80 mapping, use port-forward as a fallback. The ingress Service name includes the Helm release hash (not `ingress-nginx-controller`). Look it up:

```bash
kubectl --kubeconfig=../pulumi-kind/.kubeconfig get svc -n ingress-nginx
# NAME                              TYPE       CLUSTER-IP     PORT(S)
# ingress-nginx-<hash>-controller   NodePort   10.96.x.x      80:30177/TCP,443:30259/TCP
```

Then port-forward or use the NodePort (e.g. `30177`):

```bash
INGRESS_SVC=$(kubectl --kubeconfig=../pulumi-kind/.kubeconfig get svc -n ingress-nginx \
  -o jsonpath='{.items[?(@.spec.ports[0].port==80)].metadata.name}')
kubectl --kubeconfig=../pulumi-kind/.kubeconfig port-forward -n ingress-nginx "svc/$INGRESS_SVC" 8080:80
curl -H 'Host: echo-api.local' http://localhost:8080/health

# Or via NodePort (no port-forward):
curl -H 'Host: echo-api.local' http://127.0.0.1:30177/health
```

## Deploy

This project uses a uv-managed virtual environment (`.venv`) and Python **3.14+** (see `pyproject.toml`). Pulumi uses a local file backend; set an empty passphrase for local dev:

```bash
export PULUMI_CONFIG_PASSPHRASE=""
```

```bash
# Build and load image into Kind
./scripts/build-image.sh

# Install Python deps and deploy
uv sync
pulumi stack select local    # or: pulumi stack init local
pulumi up
```

## Endpoints

| URL | Description |
|-----|-------------|
| `http://echo-api.local/health` | Liveness/readiness probe |
| `http://echo-api.local/echo` | Echo method, path, headers, body as JSON |
| `http://echo-api.local/metrics` | Prometheus metrics (cluster-internal scrape) |

### Examples

```bash
curl http://echo-api.local/health
curl http://echo-api.local/echo
curl -X POST http://echo-api.local/echo -d 'hello'
```

`/echo` accepts an optional `delay` query parameter (Go duration, e.g. `3s`, `500ms`) that sleeps before responding. Useful for load-testing KEDA autoscaling by keeping requests in-flight:

```bash
curl 'http://echo-api.local/echo?delay=5s'
```

## Autoscaling

KEDA `ScaledObject` scales the Deployment when:

```
avg(echo_api_http_requests_in_flight) per pod > cpuCores (default: 2)
```

Config in [`Pulumi.local.yaml`](Pulumi.local.yaml):

| Key | Default | Description |
|-----|---------|-------------|
| `cpuCores` | `2` | CPU limit per pod and KEDA threshold |
| `maxReplicas` | `3` | Max pods (matches Kind worker count) |
| `bootstrapIngress` | `true` | Install ingress-nginx Helm chart |
| `bootstrapKeda` | `true` | Install KEDA operator Helm chart |

### Verify scaling

```bash
# Watch pods spread across nodes
kubectl --kubeconfig=../pulumi-kind/.kubeconfig get pods -n echo-api -o wide -w

# Check ScaledObject status
kubectl --kubeconfig=../pulumi-kind/.kubeconfig get scaledobject -n echo-api

# Load test with slow requests to raise in-flight concurrency (install hey: brew install hey)
hey -z 30s -c 50 'http://echo-api.local/echo?delay=10s'

# Or with curl in parallel:
for i in $(seq 1 20); do
  curl -s -o /dev/null 'http://echo-api.local/echo?delay=15s' &
done
kubectl --kubeconfig=../pulumi-kind/.kubeconfig get pods -n echo-api -o wide -w
```

Under load, replica count should increase; a second pod should land on a different node. Fast requests alone may not trigger scaling because in-flight count stays low. After load stops, replicas scale back toward 1.

Query in-flight requests in Prometheus (port-forward Grafana/Prometheus or use existing setup):

```promql
sum(echo_api_http_requests_in_flight{namespace="echo-api"})
```

## Configuration

Stack config namespace is `echo-api` (see [`Pulumi.local.yaml`](Pulumi.local.yaml)):

```yaml
config:
  echo-api:kubeconfig: ../pulumi-kind/.kubeconfig
  echo-api:host: echo-api.local
  echo-api:image: echo-api:local
  echo-api:cpuCores: "2"
  echo-api:maxReplicas: "3"
  echo-api:bootstrapIngress: "true"
  echo-api:bootstrapKeda: "true"
  echo-api:prometheusService: kube-prometheus-prometheus.monitoring.svc.cluster.local:9090
```

## Cleanup

```bash
pulumi destroy
```

To remove ingress-nginx and KEDA as well, keep `bootstrapIngress` and `bootstrapKeda` enabled before destroy.

## Files

| File | Purpose |
|------|---------|
| `__main__.py` | Pulumi program: ingress, KEDA, Deployment, Service, Ingress, ServiceMonitor, ScaledObject |
| `api/main.go` | Go echo API with Prometheus in-flight gauge |
| `api/Dockerfile` | Multi-stage container build |
| `scripts/build-image.sh` | Build image and `kind load docker-image` |
