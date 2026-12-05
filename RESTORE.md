# Restoring EZR Project Tracker from backup

Two things are backed up every night to Google Drive (ezrtracker@gmail.com, folder "EZR Backups"):
1. The database dump: `ezr_YYYY-MM-DD_HHMM.sql.gz`
2. The uploaded photos/documents: the `files` sub-folder (copy of `/var/www/ezr_files`)

To restore, you need BOTH, because the database only stores the file names.

```
# 1. database (into an empty database)
gunzip -c ezr_YYYY-MM-DD_HHMM.sql.gz | runuser -u postgres -- psql ezr_db_restore

# 2. files
rclone copy "ezrdrive:EZR Backups/files" /var/www/ezr_files
chown -R <service user> /var/www/ezr_files
```
Make sure `FILE_STORE_ROOT=/var/www/ezr_files` is in `/var/www/ezr/.env`, then `systemctl restart ezr`.
