"""Thorax AI AWS architecture as a draw.io file (AWS 2021 icon set, mxgraph.aws4). Absolute coordinates, parent = layer 1."""
from xml.sax.saxutils import escape
import sys

ICON = ("sketch=0;outlineConnect=0;fontColor=#232F3E;gradientColor=none;strokeColor=#ffffff;dashed=0;"
        "verticalLabelPosition=bottom;verticalAlign=top;align=center;html=1;fontSize=12;fontStyle=0;aspect=fixed;"
        "shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.{res};fillColor={fill};")
PLAIN = ("sketch=0;outlineConnect=0;fontColor=#232F3E;gradientColor=none;fillColor={fill};strokeColor=none;dashed=0;"
         "verticalLabelPosition=bottom;verticalAlign=top;align=center;html=1;fontSize=12;fontStyle=0;aspect=fixed;"
         "pointerEvents=1;shape=mxgraph.aws4.{shape};")
GROUP = ("points=[[0,0],[0.25,0],[0.5,0],[0.75,0],[1,0],[1,0.25],[1,0.5],[1,0.75],[1,1],[0.75,1],[0.5,1],[0.25,1],[0,1],[0,0.75],[0,0.5],[0,0.25]];"
         "outlineConnect=0;gradientColor=none;html=1;whiteSpace=wrap;fontSize=13;fontStyle=1;container=0;pointerEvents=0;"
         "collapsible=0;recursiveResize=0;shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.{icon};strokeColor={stroke};"
         "fillColor={fill};verticalAlign=top;align=left;spacingLeft=30;fontColor={font};dashed={dashed};")
BOX = "rounded=1;whiteSpace=wrap;html=1;arcSize=6;fillColor={fill};strokeColor={stroke};fontColor=#232F3E;fontSize=12;verticalAlign={va};align=center;dashed={dashed};"
EDGE = ("edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;html=1;endArrow=block;endFill=1;"
        "strokeColor={c};strokeWidth=2;fontSize=11;fontColor=#232F3E;labelBackgroundColor=#ffffff;dashed={dashed};{extra}")

cells, n = [], [1]
def nid():
    n[0] += 1
    return f"c{n[0]}"
def vertex(label, style, x, y, w, h, id=None):
    id = id or nid()
    cells.append(f'<mxCell id="{id}" value="{escape(label, {chr(34): "&quot;"})}" style="{style}" vertex="1" parent="1">'
                 f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
    return id
def edge(src, dst, label="", color="#545B64", dashed=0, exit=None, entry=None, points=()):
    extra = (f"exitX={exit[0]};exitY={exit[1]};exitDx=0;exitDy=0;" if exit else "") +             (f"entryX={entry[0]};entryY={entry[1]};entryDx=0;entryDy=0;" if entry else "")
    pts = "".join(f'<mxPoint x="{x}" y="{y}"/>' for x, y in points)
    geo = f'<mxGeometry relative="1" as="geometry"><Array as="points">{pts}</Array></mxGeometry>' if pts else '<mxGeometry relative="1" as="geometry"/>'
    cells.append(f'<mxCell id="{nid()}" value="{escape(label)}" style="{EDGE.format(c=color, dashed=dashed, extra=extra)}" edge="1" '
                 f'parent="1" source="{src}" target="{dst}">{geo}</mxCell>')
def group(label, icon, x, y, w, h, stroke, fill="none", font=None, dashed=0):
    return vertex(label, GROUP.format(icon=icon, stroke=stroke, fill=fill, font=font or stroke, dashed=dashed), x, y, w, h)
def icon(label, res, fill, x, y, size=64):
    return vertex(label, ICON.format(res=res, fill=fill), x, y, size, size)
def plain(label, shape, fill, x, y, w=64, h=64):
    return vertex(label, PLAIN.format(shape=shape, fill=fill), x, y, w, h)
def box(label, x, y, w, h, fill="#FFFFFF", stroke="#545B64", va="middle", dashed=0):
    return vertex(label, BOX.format(fill=fill, stroke=stroke, va=va, dashed=dashed), x, y, w, h)

ORANGE, RED, GREEN, PURPLE, PINK = "#ED7100", "#DD344C", "#7AA116", "#C925D1", "#E7157B"

# Title
vertex("<b>Thorax AI: AWS deployment</b> (live, December 2026)", "text;html=1;fontSize=20;fontColor=#232F3E;align=left;verticalAlign=middle;", 40, 10, 700, 40)

# Containers, drawn first so everything else sits on top
group("AWS Cloud", "group_aws_cloud_alt", 300, 60, 1010, 990, "#232F3E")
group("Region: Asia Pacific (Sydney) ap-southeast-2", "group_region", 320, 100, 970, 930, "#00A4A6", dashed=1)
group("VPC thorax · 10.20.0.0/16", "group_vpc2", 340, 145, 680, 840, "#8C4FFF", font="#AAB7B8")
group("Public subnet · ap-southeast-2a", "group_public_subnet", 360, 185, 640, 470, "#7AA116", fill="#F2F6E8", font="#248814")
ec2 = group("EC2 instance thorax-app · t3.small · Docker Compose", "group_ec2_instance_contents", 440, 220, 540, 400, "#D86613")
group("Private subnet · AZ a (DB subnet group)", "group_private_subnet", 360, 690, 320, 270, "#00A4A6", fill="#E6F6F7", font="#147EBA")
group("Private subnet · AZ b", "group_private_subnet", 700, 690, 300, 270, "#00A4A6", fill="#E6F6F7", font="#147EBA")
box("<b>Modal · US East</b><br>external GPU cloud<br>(AWS GPU quota was refused)", 1340, 270, 440, 430, fill="#FFF4EA", stroke="#ED7100", va="top", dashed=1)

# People and the internet (left)
users = plain("Doctors, residents,<br>technicians, admins<br>(web browser)", "users", "#232F3E", 30, 330, 78, 78)
inet = plain("Internet", "internet_alt2", "#232F3E", 170, 330, 78, 78)
dns = box("<b>DuckDNS</b><br>thorax-capstone<br>.duckdns.org", 0, 490, 140, 70, stroke="#879196")
le = box("<b>Let's Encrypt</b><br>TLS certificate", 0, 610, 140, 60, stroke="#879196")
dev = plain("Developer<br>(laptop)", "client", "#232F3E", 40, 880, 60, 60)

# Public subnet and the app server
eip = plain("Elastic IP", "elastic_ip_address", ORANGE, 380, 340, 48, 48)
caddy = box("<b>Caddy</b><br>HTTPS :443<br>reverse proxy", 470, 320, 130, 80, fill="#FDF0E6", stroke="#D86613")
web = box("<b>Next.js web</b><br>screens + /api proxy", 630, 320, 130, 80, fill="#FDF0E6", stroke="#D86613")
api = box("<b>FastAPI</b><br>readings, gates,<br>case search, AI jobs", 790, 320, 140, 80, fill="#FDF0E6", stroke="#D86613")
ebs = icon("EBS volume<br>X-ray images", "elastic_block_store", GREEN, 640, 480)

# Private subnets
rds = icon("RDS PostgreSQL 18.3<br>db.t4g.micro · encrypted<br>single-AZ · TLS only", "rds", PURPLE, 856, 780)
box("no standby<br>(single-AZ, Free plan)", 430, 790, 180, 60, stroke="#879196", dashed=1)

# Regional services outside the VPC
ssm = icon("Systems Manager<br>Run Command (deploy)", "systems_manager", PINK, 1110, 215)
params = plain("Parameter Store<br>DB password, model key,<br>model URLs", "parameter_store", PINK, 1118, 470, 48, 56)
iam = plain("IAM role thorax-app<br>(instance profile)", "role", "#DD344C", 1110, 590, 64, 36)
s3 = icon("S3 thorax-files<br>model adapter, backups", "s3", GREEN, 1110, 760)

# Modal
m1 = plain("vLLM · M1<br>MedGemma 1.5 4B + M1<br>NVIDIA L4", "traditional_server", "#232F3E", 1450, 321, 45, 78)
b1 = plain("vLLM · B1<br>MedGemma 1.5 4B + B1<br>NVIDIA L4", "traditional_server", "#232F3E", 1450, 520, 45, 78)
vol = vertex("Modal volume<br>merged weights", ICON.format(res="elastic_file_system", fill=GREEN).replace(
    "verticalLabelPosition=bottom;verticalAlign=top;align=center;", "labelPosition=right;verticalLabelPosition=middle;align=left;verticalAlign=middle;"),
    1580, 432, 56, 56)

# Source code
gh = box("<b>GitHub</b><br>branch vietanh", 1400, 1060, 160, 60, stroke="#232F3E")

# Request path
edge(users, inet, "HTTPS")
edge(users, dns, "", dashed=1, exit=(0, 0.5), entry=(0.1, 0), points=[(14, 369)])
edge(inet, eip)
edge(eip, caddy)
edge(caddy, web)
edge(web, api, "/api/v1")
edge(api, ebs, "images", color="#7AA116", exit=(0.3, 1), entry=(1, 0.5), points=[(832, 512)])
edge(api, rds, "PostgreSQL :5432<br>TLS verify-full", color="#C925D1", exit=(0.7, 1), entry=(0.5, 0))
edge(api, m1, "HTTPS + API key: Analyze, Ask AI", color=ORANGE, exit=(1, 0.5), entry=(0, 0.5))
edge(api, b1, "Ask AI with B1 chosen", color=ORANGE, dashed=1, exit=(1, 0.75), entry=(0, 0.5), points=[(1380, 380), (1380, 559)])
edge(m1, vol, "", color="#7AA116", dashed=1, exit=(1, 0.5), entry=(0.5, 0), points=[(1608, 360)])
edge(b1, vol, "", color="#7AA116", dashed=1, exit=(1, 0.5), entry=(0.5, 1), points=[(1608, 559)])
edge(le, caddy, "certificate", dashed=1, exit=(1, 0.5), entry=(0.5, 1), points=[(535, 640)])
# Operations
edge(dev, ssm, "deploy command", color=PINK, exit=(1, 0.5), entry=(1, 0.5), points=[(250, 910), (250, 1005), (1210, 1005), (1210, 247)])
edge(ssm, ec2, "aws-deploy.sh", color=PINK, exit=(0, 0.5), entry=(1, 0.0675))
edge(ec2, params, "secrets → .env", color=PINK, dashed=1, exit=(1, 0.695), entry=(0, 0.5))
edge(iam, ec2, "attached", color="#DD344C", dashed=1, exit=(0, 0.5), entry=(1, 0.97))
edge(ec2, gh, "git pull", dashed=1, exit=(1, 0.9), entry=(0.5, 0), points=[(1260, 580), (1260, 1040), (1480, 1040)])
edge(dev, gh, "git push", dashed=1, exit=(0, 0.5), entry=(0, 0.5), points=[(20, 910), (20, 1090)])

xml = ('<mxfile host="app.diagrams.net"><diagram id="thorax-aws" name="Thorax AI AWS">'
       '<mxGraphModel dx="1800" dy="1100" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" '
       'page="1" pageScale="1" pageWidth="1754" pageHeight="1240" math="0" shadow="0"><root>'
       '<mxCell id="0"/><mxCell id="1" parent="0"/>' + "".join(cells) + "</root></mxGraphModel></diagram></mxfile>")
open(sys.argv[1], "w", encoding="utf-8").write(xml)
print("cells:", len(cells))
