import os

import pulumi
import pulumi_kubernetes as k8s

config = pulumi.Config("echo-api")

kubeconfig_path = os.path.abspath(
    config.get("kubeconfig")
    or os.path.join(os.path.dirname(__file__), "..", "pulumi-kind", ".kubeconfig")
)
host = config.get("host") or "echo-api.local"
image = config.get("image") or "echo-api:local"
cpu_cores = config.get("cpuCores") or "2"
max_replicas = int(config.get("maxReplicas") or "3")
bootstrap_ingress = (
    config.get_bool("bootstrapIngress") if config.get("bootstrapIngress") is not None else True
)
bootstrap_keda = config.get_bool("bootstrapKeda") if config.get("bootstrapKeda") is not None else True
prometheus_service = (
    config.get("prometheusService")
    or "kube-prometheus-prometheus.monitoring.svc.cluster.local:9090"
)

namespace_name = "echo-api"
app_labels = {"app": "echo-api"}

k8s_provider = k8s.Provider(
    "kind",
    kubeconfig=open(kubeconfig_path).read(),
)

k8s_opts = pulumi.ResourceOptions(provider=k8s_provider)
depends_on: list[pulumi.Resource] = []

if bootstrap_ingress:
    ingress_ns = k8s.core.v1.Namespace(
        "ingress-nginx",
        metadata=k8s.meta.v1.ObjectMetaArgs(name="ingress-nginx"),
        opts=k8s_opts,
    )
    ingress_nginx = k8s.helm.v3.Release(
        "ingress-nginx",
        k8s.helm.v3.ReleaseArgs(
            chart="ingress-nginx",
            version="4.12.1",
            namespace="ingress-nginx",
            repository_opts=k8s.helm.v3.RepositoryOptsArgs(
                repo="https://kubernetes.github.io/ingress-nginx",
            ),
            values={
                "controller": {
                    "hostPort": {"enabled": True},
                    "service": {"type": "NodePort"},
                    "nodeSelector": {"ingress-ready": "true"},
                    "tolerations": [
                        {
                            "key": "node-role.kubernetes.io/control-plane",
                            "operator": "Equal",
                            "effect": "NoSchedule",
                        }
                    ],
                },
            },
        ),
        opts=pulumi.ResourceOptions.merge(
            k8s_opts,
            pulumi.ResourceOptions(depends_on=[ingress_ns]),
        ),
    )
    depends_on.append(ingress_nginx)

if bootstrap_keda:
    keda_ns = k8s.core.v1.Namespace(
        "keda",
        metadata=k8s.meta.v1.ObjectMetaArgs(name="keda"),
        opts=k8s_opts,
    )
    keda = k8s.helm.v3.Release(
        "keda",
        k8s.helm.v3.ReleaseArgs(
            chart="keda",
            version="2.16.1",
            namespace="keda",
            repository_opts=k8s.helm.v3.RepositoryOptsArgs(
                repo="https://kedacore.github.io/charts",
            ),
        ),
        opts=pulumi.ResourceOptions.merge(
            k8s_opts,
            pulumi.ResourceOptions(depends_on=[keda_ns]),
        ),
    )
    depends_on.append(keda)

namespace = k8s.core.v1.Namespace(
    "echo-api",
    metadata=k8s.meta.v1.ObjectMetaArgs(name=namespace_name),
    opts=k8s_opts,
)
depends_on.append(namespace)

deployment = k8s.apps.v1.Deployment(
    "echo-api",
    metadata=k8s.meta.v1.ObjectMetaArgs(
        name="echo-api",
        namespace=namespace_name,
        labels=app_labels,
    ),
    spec=k8s.apps.v1.DeploymentSpecArgs(
        replicas=1,
        selector=k8s.meta.v1.LabelSelectorArgs(match_labels=app_labels),
        template=k8s.core.v1.PodTemplateSpecArgs(
            metadata=k8s.meta.v1.ObjectMetaArgs(labels=app_labels),
            spec=k8s.core.v1.PodSpecArgs(
                containers=[
                    k8s.core.v1.ContainerArgs(
                        name="echo-api",
                        image=image,
                        image_pull_policy="IfNotPresent",
                        ports=[k8s.core.v1.ContainerPortArgs(container_port=8080, name="http")],
                        resources=k8s.core.v1.ResourceRequirementsArgs(
                            requests={"cpu": cpu_cores},
                            limits={"cpu": cpu_cores},
                        ),
                        readiness_probe=k8s.core.v1.ProbeArgs(
                            http_get=k8s.core.v1.HTTPGetActionArgs(path="/health", port=8080),
                            initial_delay_seconds=2,
                            period_seconds=5,
                        ),
                        liveness_probe=k8s.core.v1.ProbeArgs(
                            http_get=k8s.core.v1.HTTPGetActionArgs(path="/health", port=8080),
                            initial_delay_seconds=5,
                            period_seconds=10,
                        ),
                    )
                ],
                affinity=k8s.core.v1.AffinityArgs(
                    pod_anti_affinity=k8s.core.v1.PodAntiAffinityArgs(
                        preferred_during_scheduling_ignored_during_execution=[
                            k8s.core.v1.WeightedPodAffinityTermArgs(
                                weight=100,
                                pod_affinity_term=k8s.core.v1.PodAffinityTermArgs(
                                    label_selector=k8s.meta.v1.LabelSelectorArgs(
                                        match_labels=app_labels,
                                    ),
                                    topology_key="kubernetes.io/hostname",
                                ),
                            )
                        ],
                    ),
                ),
            ),
        ),
    ),
    opts=pulumi.ResourceOptions.merge(
        k8s_opts,
        pulumi.ResourceOptions(depends_on=depends_on),
    ),
)

service = k8s.core.v1.Service(
    "echo-api",
    metadata=k8s.meta.v1.ObjectMetaArgs(
        name="echo-api",
        namespace=namespace_name,
        labels=app_labels,
    ),
    spec=k8s.core.v1.ServiceSpecArgs(
        selector=app_labels,
        ports=[
            k8s.core.v1.ServicePortArgs(
                name="http",
                port=8080,
                target_port=8080,
            )
        ],
    ),
    opts=pulumi.ResourceOptions.merge(
        k8s_opts,
        pulumi.ResourceOptions(depends_on=[deployment]),
    ),
)

service_monitor = k8s.apiextensions.CustomResource(
    "echo-api-servicemonitor",
    api_version="monitoring.coreos.com/v1",
    kind="ServiceMonitor",
    metadata={
        "name": "echo-api",
        "namespace": namespace_name,
        "labels": {
            "app": "echo-api",
            "release": "kube-prometheus",
        },
    },
    spec={
        "selector": {"matchLabels": app_labels},
        "endpoints": [
            {
                "port": "http",
                "path": "/metrics",
                "scheme": "http",
                "interval": "15s",
            }
        ],
    },
    opts=pulumi.ResourceOptions.merge(
        k8s_opts,
        pulumi.ResourceOptions(depends_on=[service]),
    ),
)

ingress = k8s.networking.v1.Ingress(
    "echo-api",
    metadata=k8s.meta.v1.ObjectMetaArgs(
        name="echo-api",
        namespace=namespace_name,
        annotations={
            "nginx.ingress.kubernetes.io/ssl-redirect": "false",
        },
    ),
    spec=k8s.networking.v1.IngressSpecArgs(
        ingress_class_name="nginx",
        rules=[
            k8s.networking.v1.IngressRuleArgs(
                host=host,
                http=k8s.networking.v1.HTTPIngressRuleValueArgs(
                    paths=[
                        k8s.networking.v1.HTTPIngressPathArgs(
                            path="/",
                            path_type="Prefix",
                            backend=k8s.networking.v1.IngressBackendArgs(
                                service=k8s.networking.v1.IngressServiceBackendArgs(
                                    name="echo-api",
                                    port=k8s.networking.v1.ServiceBackendPortArgs(number=8080),
                                ),
                            ),
                        )
                    ],
                ),
            )
        ],
    ),
    opts=pulumi.ResourceOptions.merge(
        k8s_opts,
        pulumi.ResourceOptions(depends_on=[service]),
    ),
)

scaled_object = k8s.apiextensions.CustomResource(
    "echo-api-scaledobject",
    api_version="keda.sh/v1alpha1",
    kind="ScaledObject",
    metadata={
        "name": "echo-api",
        "namespace": namespace_name,
    },
    spec={
        "scaleTargetRef": {"name": "echo-api"},
        "minReplicaCount": 1,
        "maxReplicaCount": max_replicas,
        "pollingInterval": 15,
        "cooldownPeriod": 60,
        "triggers": [
            {
                "type": "prometheus",
                "metadata": {
                    "serverAddress": f"http://{prometheus_service}",
                    "metricName": "echo_api_http_requests_in_flight",
                    "query": f'sum(echo_api_http_requests_in_flight{{namespace="{namespace_name}"}})',
                    "threshold": cpu_cores,
                    "activationThreshold": "0",
                    "metricType": "AverageValue",
                },
            }
        ],
    },
    opts=pulumi.ResourceOptions.merge(
        k8s_opts,
        pulumi.ResourceOptions(depends_on=[deployment, service_monitor]),
    ),
)

pulumi.export("namespace", namespace_name)
pulumi.export("url", f"http://{host}")
pulumi.export("health_url", f"http://{host}/health")
pulumi.export("echo_url", f"http://{host}/echo")
pulumi.export("hosts_entry", f"127.0.0.1 {host}")
pulumi.export(
    "verify_pods",
    f"kubectl --kubeconfig={kubeconfig_path} get pods -n {namespace_name} -o wide",
)
pulumi.export(
    "verify_scaledobject",
    f"kubectl --kubeconfig={kubeconfig_path} get scaledobject -n {namespace_name}",
)
pulumi.export(
    "load_test",
    f"hey -z 30s -c 50 http://{host}/echo",
)
