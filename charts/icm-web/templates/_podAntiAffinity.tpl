{{/*
Pod anti-affinity of the webadapter pods.
Spreads the webadapter pods over the nodes (topology key kubernetes.io/hostname).
- webadapter.podAntiAffinity.enabled (default: true) enables/disables the anti-affinity
- webadapter.podAntiAffinity.required (default: true) switches between the required (hard) and the preferred (soft) rule
- the deprecated webadapter.schedulePodsPreferredEvenlyAcrossNodes=false still disables the anti-affinity
- the types of enabled and required are validated by values.schema.json
*/}}
{{- define "icm-web.webadapter.affinity" -}}
{{- $root := .root | default . -}}
{{- $config := $root.Values.webadapter.podAntiAffinity | default dict -}}
{{- $enabled := true -}}
{{- if hasKey $config "enabled" -}}
  {{- $enabled = $config.enabled -}}
{{- end -}}
{{- /* Remove the deprecated schedulePodsPreferredEvenlyAcrossNodes with the next major version */ -}}
{{- if and (hasKey $root.Values.webadapter "schedulePodsPreferredEvenlyAcrossNodes") (not $root.Values.webadapter.schedulePodsPreferredEvenlyAcrossNodes) -}}
  {{- $enabled = false -}}
{{- end -}}
{{- $required := true -}}
{{- if hasKey $config "required" -}}
  {{- $required = $config.required -}}
{{- end -}}
{{- if $enabled -}}
affinity:
  podAntiAffinity:
    {{- if $required }}
    requiredDuringSchedulingIgnoredDuringExecution:
      - topologyKey: "kubernetes.io/hostname"
        labelSelector:
          matchLabels:
            {{- include "icm-web.selectorLabels" . | nindent 12 }}
    {{- else }}
    preferredDuringSchedulingIgnoredDuringExecution:
      - weight: 100
        podAffinityTerm:
          topologyKey: "kubernetes.io/hostname"
          labelSelector:
            matchLabels:
              {{- include "icm-web.selectorLabels" . | nindent 14 }}
    {{- end }}
{{- end }}
{{- end -}}
