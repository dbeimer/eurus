---
name: deploy-nginx
description: Install and configure Nginx on Ubuntu/Debian
category: devops
tags: [linux, nginx, web, server]
version: "1.0"
---

# Deploy Nginx on Ubuntu

## When to use
The user wants to install Nginx as a web server on a fresh Ubuntu or Debian machine.

## Steps
1. Update package index and install:
   ```bash
   sudo apt update && sudo apt install nginx -y
   ```
2. Enable Nginx to start on boot:
   ```bash
   sudo systemctl enable nginx
   ```
3. Start the service:
   ```bash
   sudo systemctl start nginx
   ```

## Verify
```bash
curl localhost
systemctl status nginx
```

## Common locations
- Main config: `/etc/nginx/nginx.conf`
- Sites available: `/etc/nginx/sites-available/`
- Sites enabled: `/etc/nginx/sites-enabled/`

## Enable a site
```bash
sudo ln -s /etc/nginx/sites-available/mysite /etc/nginx/sites-enabled/
sudo nginx -t          # test config
sudo nginx -s reload   # apply changes
```
