.PHONY: up ingest down reset logs smoke test psql

up:            ## build and start db, api, web
	docker compose up -d --build

ingest:        ## download flood zones + buildings and compute exposure
	docker compose run --rm --build ingest

down:          ## stop containers (keeps data)
	docker compose down

reset:         ## stop containers and delete the database volume
	docker compose down -v

logs:
	docker compose logs -f --tail=100

smoke:         ## check the running stack end to end
	./scripts/smoke.sh

psql:
	docker compose exec db psql -U floodsafe -d floodsafe

test:          ## unit tests (needs python3 + pytest + starlette locally)
	cd ingest && python3 -m pytest -q
	cd api && python3 -m pytest -q
