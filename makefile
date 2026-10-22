# Make targets for the Chapter 1 pipeline. Run `make help` for the list.
# Every target calls the CLI inside .venv; nothing here needs to be edited.

PYTHON ?= python3.11
VENV ?= .venv
BIN = $(VENV)/bin

# The trial writes to its own folder so it never mixes with the real data.
TRIAL_DIR ?= $(HOME)/ch1-trial
TRIAL = CH1RUNS_DATA_DIR=$(TRIAL_DIR)/data CH1RUNS_REPORTS_DIR=$(TRIAL_DIR)/reports $(BIN)/ch1runs
TRIAL_MONTH = --start-month 2024-03 --end-month 2024-03

.PHONY: help setup test lint smoke trial chunk1 chunk2 chunk3 chunk4 chunk5 chunk7 qa checksums

help: ## list targets
	@grep -E '^[a-z0-9]+:.*## ' Makefile | sed -E 's/:.*## /\t/'

setup: ## create .venv with the pinned dependencies
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip
	$(BIN)/pip install -r requirements.lock.txt
	$(BIN)/pip install --no-deps -e .
	$(BIN)/pip install -r requirements-dev.txt

test: ## offline tests (no network)
	$(BIN)/pytest

lint: ## style and error checks
	$(BIN)/ruff check src tests

smoke: ## check the RPC endpoint and the exchanges can run chunks 1-5
	$(BIN)/ch1runs smoke

trial: ## chunks 1-3 for 1-7 Mar 2024 (pilot window), written to ~/ch1-trial
	$(TRIAL) hours --start 2024-03-01 --end 2024-03-07
	$(TRIAL) registry
	$(TRIAL) logs $(TRIAL_MONTH)
	$(TRIAL) decode $(TRIAL_MONTH)
	$(TRIAL) state $(TRIAL_MONTH)
	-$(TRIAL) qa all

chunk1: ## hour index R01, then its checks
	$(BIN)/ch1runs hours
	$(BIN)/ch1runs qa hours

chunk2: ## registry, raw logs, decoded R02-R04, then their checks
	$(BIN)/ch1runs registry
	$(BIN)/ch1runs logs
	$(BIN)/ch1runs decode
	$(BIN)/ch1runs qa logs

chunk3: ## hourly contract state R05, then its checks
	$(BIN)/ch1runs state
	$(BIN)/ch1runs qa state

chunk4: ## Compound v3 (R06, R07) and Sky (R08, R09), then their checks
	$(BIN)/ch1runs hours
	$(BIN)/ch1runs qa hours
	$(BIN)/ch1runs comet-registry
	$(BIN)/ch1runs comet-logs
	$(BIN)/ch1runs comet-decode
	$(BIN)/ch1runs comet-state
	$(BIN)/ch1runs sky-rates
	$(BIN)/ch1runs sky-state
	$(BIN)/ch1runs qa comet
	$(BIN)/ch1runs qa sky

chunk5: ## exchange prices R10, price sources, on-chain prices R11 (Balancer's, Uniswap v4's), Chainlink, checks
	$(BIN)/ch1runs cex-prices
	$(BIN)/ch1runs price-sources
	$(BIN)/ch1runs onchain-prices
	$(BIN)/ch1runs balancer-sources
	$(BIN)/ch1runs balancer-prices
	$(BIN)/ch1runs uniswap-v4-sources
	$(BIN)/ch1runs uniswap-v4-prices
	$(BIN)/ch1runs chainlink-logs
	$(BIN)/ch1runs qa prices

chunk7: ## Compound v3 state from launch, the ledger D1, its checks (the hand audit fails until done), the audit sample
	$(BIN)/ch1runs comet-state
	$(BIN)/ch1runs qa comet
	$(BIN)/ch1runs ledger
	-$(BIN)/ch1runs qa ledger
	$(BIN)/ch1runs ledger-audit

qa: ## all checks for the chunks run so far
	$(BIN)/ch1runs qa all

checksums: ## CHECKSUMS.sha256 in the data folder, for a deposit
	$(BIN)/ch1runs checksums