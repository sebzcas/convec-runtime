# Cloud Provider Abstraction

## 1. Provider layout

The provider implementation is organized under `modules/cloud/providers/`:

```text
modules/cloud/providers/
├── cloud_provider.py
├── provider_factory.py
├── aws/
│   ├── provider.py
│   ├── converter.py
│   └── resource.py
└── openstack/
    ├── provider.py
    ├── converter.py
    └── resource.py
```

`CloudProvider` defines the shared provider abstraction. Provider-specific implementations use their respective SDKs and converters to expose selected resources in internal Convec data models.

## 2. AWS provider

The AWS provider uses `boto3`/`botocore`. It supports session construction through:

- explicit access keys (including an optional session token);
- a named AWS profile;
- the default credential chain.

Connection setup creates EC2 and STS clients, calls STS `GetCallerIdentity`, and derives account and partition metadata. Client configuration can include connection/read timeouts, connection-pool size, and retry settings.

The supplied implementation includes list/find operations for:

- EC2 instances;
- instance types;
- network interfaces;
- VPCs;
- EBS volumes.

The AWS converter transforms SDK resources into internal Convec resource representations. The provider enriches returned resources with platform, account, region, partition, and ARN-related metadata.

## 3. OpenStack provider

The OpenStack provider uses `openstacksdk`, `novaclient`, and `cinderclient`. It connects using the configured identity endpoint and credentials, applies TLS verification settings, creates the OpenStack connection, authorizes, and initializes Nova and Cinder clients.

The supplied implementation includes list/find operations for:

- servers;
- hypervisors;
- network ports/interfaces;
- flavors/server types;
- networks;
- volumes;
- projects.

The OpenStack converter maps SDK resources into internal Convec resource models.

## 4. Provider parity

The AWS and OpenStack providers do not expose identical resource coverage or identical method naming. Documentation and callers should rely on the methods actually implemented by each provider rather than assuming complete feature parity.

## 5. Resource identity

Provider-specific global resource identifiers should be reviewed for consistency before being treated as a stable external contract. In the supplied OpenStack provider source, the global-ID prefix appears to use the AWS namespace; correct that implementation before documenting the intended OpenStack identifier format.

## 6. Extension guidance

A new provider should:

1. implement the shared provider interface;
2. define connection lifecycle and credential handling;
3. expose only supported resource operations;
4. convert SDK objects into internal Convec resource models;
5. enrich resources with provider identity and location metadata;
6. register the provider through the provider factory;
7. add tests for connection failures, pagination, conversion, and resource lookup.
