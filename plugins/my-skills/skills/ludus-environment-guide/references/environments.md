# Ludus environments

Check the template names on the target server and verify role compatibility with the installed Ludus release before deploying an example.

## Basic AD Network

**Description:** Simple Active Directory network with a domain controller and a Windows workstation.

**Templates Required:**
- `win2022-server-x64-template` or `win2019-server-x64-template`
- `win11-22h2-x64-enterprise-template`

**Config:**
```yaml
ludus:
  - vm_name: "{{ range_id }}-ad-dc-win2022"
    hostname: "{{ range_id }}-DC01"
    template: win2022-server-x64-template
    vlan: 10
    ip_last_octet: 11
    ram_gb: 4
    cpus: 2
    windows:
      sysprep: true
    domain:
      fqdn: ludus.network
      role: primary-dc

  - vm_name: "{{ range_id }}-ad-win11"
    hostname: "{{ range_id }}-WIN11"
    template: win11-22h2-x64-enterprise-template
    vlan: 10
    ip_last_octet: 21
    ram_gb: 4
    cpus: 2
    windows:
      sysprep: true
    domain:
      fqdn: ludus.network
      role: member
```

## SCCM Lab

**Description:** Full Microsoft Configuration Manager (SCCM) environment with site server, SQL, distribution point, management point, DC, and workstation.

**Templates Required:**
- `win2022-server-x64-template`
- `win11-22h2-x64-enterprise-template`

**Collection:** `synzack.ludus_sccm`

**Important Notes:**
- `.local` domain suffixes do NOT work with SCCM - use `.domain` or `.lab`
- All 4 site server roles required (no standalone option)
- All SCCM hostnames must be 15 chars or less

**Setup:**
1. Add the `synzack.ludus_sccm` ansible collection.
2. Fetch the current range config, edit it to add the SCCM roles (see docs for a full example), and apply it back.
3. Deploy the range.

**Resources:** 6 VMs, ~24GB RAM minimum

## Elastic Security Lab

**Description:** Elastic SIEM with Elastic Agent deployed to Windows endpoints. Includes Elasticsearch, Kibana, and Fleet Server.

**Templates Required:**
- `debian-12-x64-server-template`
- `win2019-server-x64-template` (or any Windows template)

**Roles:**
- `badsectorlabs.ludus_elastic_container` (on Linux server)
- `badsectorlabs.ludus_elastic_agent` (on Windows endpoints, depends on container)

**Config Example:**
```yaml
ludus:
  - vm_name: "{{ range_id }}-elastic"
    hostname: "{{ range_id }}-elastic"
    template: debian-12-x64-server-template
    vlan: 20
    ip_last_octet: 2
    ram_gb: 8
    cpus: 4
    linux: true
    roles:
      - badsectorlabs.ludus_elastic_container

  - vm_name: "{{ range_id }}-dc"
    hostname: "{{ range_id }}-DC01"
    template: win2019-server-x64-template
    vlan: 10
    ip_last_octet: 11
    ram_gb: 4
    cpus: 2
    windows:
      sysprep: true
    domain:
      fqdn: ludus.network
      role: primary-dc
    roles:
      - name: badsectorlabs.ludus_elastic_agent
        depends_on:
          - vm_name: "{{ range_id }}-elastic"
            role: badsectorlabs.ludus_elastic_container
```
