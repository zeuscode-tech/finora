.PHONY: up down migrate test check reset
up:
	docker compose up --build -d
migrate:
	docker compose exec api python manage.py migrate
check:
	docker compose exec api python manage.py check --deploy
test:
	docker compose exec api python manage.py test
	docker compose exec frontend npm test
down:
	docker compose down
reset:
	docker compose down -v
