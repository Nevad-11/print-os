-- An organisation may ask its members for a second factor: without one, its workspaces stay closed to them (access.py).
ALTER TABLE cloud.organizations ADD COLUMN factor_required boolean NOT NULL DEFAULT false;
